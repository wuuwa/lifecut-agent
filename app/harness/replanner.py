import json

from app.core.schemas import (
    AgentContext,
    AgentTask,
    ExecutionSnapshot,
    ReplanDecision,
    SupervisorPlan,
)


class Replanner:
    def __init__(
        self,
        llm_client,
        llm_runner,
        context_builder,
        plan_guardrail,
        registry,
        event_emitter,
    ):
        self.llm_client = llm_client
        self.llm_runner = llm_runner
        self.context_builder = context_builder
        self.plan_guardrail = plan_guardrail
        self.registry = registry
        self.event_emitter = event_emitter

    def replan(
        self,
        current_plan: SupervisorPlan,
        task: AgentTask,
        context: AgentContext,
        snapshot: ExecutionSnapshot,
    ) -> ReplanDecision:
        target_revision = current_plan.revision + 1
        bundle = self.context_builder.build(
            agent_name="replanner",
            task=task,
            full_memory=context.memory,
            completed_results={},
            user_profile=context.user_profile,
            execution_snapshot=snapshot,
            active_plan=current_plan,
        )

        llm_result = self.llm_runner.generate(
            client=self.llm_client,
            system_prompt=self._system_prompt(),
            user_prompt=self._user_prompt(
                payload=bundle.payload,
                available_agents=self._available_agents(),
            ),
            parent_trace_id=context.current_trace_id,
            request_id=context.request_id,
            metadata={
                "called_by": "replanner",
                "purpose": "dynamic_replan",
                "operation_id": f"{context.run_id}:replan:{target_revision}",
                "context_audit": bundle.audit.model_dump(),
            },
        )

        if not llm_result.success:
            return self._reject(f"LLM调用失败：{llm_result.error}")

        if not llm_result.text.strip():
            return self._reject("LLM输出为空")

        try:
            decision = ReplanDecision.model_validate_json(llm_result.text)
        except Exception as exc:
            return self._reject(f"ReplanDecision解析失败：{exc}")

        if not decision.should_replan:
            return ReplanDecision(
                should_replan=False,
                reason=decision.reason or "LLM决定不重规划",
                revised_plan=None,
                preserved_step_ids=decision.preserved_step_ids,
                replaced_step_ids=decision.replaced_step_ids,
            )

        if decision.revised_plan is None:
            return self._reject("should_replan=true 但 revised_plan 为空")

        validation_error = self._validate_decision(
            decision=decision,
            current_plan=current_plan,
            snapshot=snapshot,
        )
        if validation_error is not None:
            return self._reject(validation_error)

        guardrail_result = self.plan_guardrail.check(decision.revised_plan)
        if not guardrail_result.passed:
            return self._reject(
                "PlanGuardrail校验失败："
                + "；".join(guardrail_result.violations)
            )

        return self._normalize_decision(
            decision=decision,
            snapshot=snapshot,
        )

    def _system_prompt(self) -> str:
        return (
            "你是 Multi-Agent Harness 的动态重规划器。\n"
            "只输出 ReplanDecision JSON，不输出 Markdown。\n\n"
            "规则：\n"
            "1. revised_plan.revision = 当前 revision + 1\n"
            "2. revised_plan.parent_revision = 当前 revision\n"
            "3. 已成功步骤必须保留，且定义不能改变\n"
            "4. 已成功步骤不得再次执行\n"
            "5. 失败步骤如需替换，必须使用新的 step_id\n"
            "6. 只能使用已注册的 Agent\n"
            "7. 不允许循环依赖\n"
            "8. 新增待执行步骤不能超过 remaining_step_budget\n"
            "9. 无法安全重规划时 should_replan=false"
        )

    def _user_prompt(
        self,
        payload: dict,
        available_agents: list[str],
    ) -> str:
        return json.dumps(
            {
                "context": payload,
                "available_agents": available_agents,
            },
            ensure_ascii=False,
            default=str,
        )

    def _available_agents(self) -> list[str]:
        return [
            agent_name
            for agent_name in self.registry.list_agents()
            if agent_name != "supervisor_agent"
        ]

    def _reject(self, reason: str) -> ReplanDecision:
        return ReplanDecision(
            should_replan=False,
            reason=reason,
            revised_plan=None,
            preserved_step_ids=[],
            replaced_step_ids=[],
        )

    def _validate_decision(
        self,
        decision: ReplanDecision,
        current_plan: SupervisorPlan,
        snapshot: ExecutionSnapshot,
    ) -> str | None:
        validators = [
            self._validate_revision,
            self._validate_preserved_steps,
            self._validate_failed_steps_replaced,
            self._validate_agents,
            self._validate_selected_agents,
            self._validate_budget,
            self._validate_acyclic,
        ]

        for validator in validators:
            error = validator(
                decision=decision,
                current_plan=current_plan,
                snapshot=snapshot,
            )
            if error is not None:
                return error

        return None

    def _normalize_decision(
        self,
        decision: ReplanDecision,
        snapshot: ExecutionSnapshot,
    ) -> ReplanDecision:
        revised_plan = decision.revised_plan
        if revised_plan is not None:
            revised_plan.selected_agents = list(
                dict.fromkeys(step.agent_name for step in revised_plan.steps)
            )

        return ReplanDecision(
            should_replan=True,
            reason=decision.reason,
            revised_plan=revised_plan,
            preserved_step_ids=list(snapshot.completed_steps.keys()),
            replaced_step_ids=list(snapshot.failed_steps.keys()),
        )

    def _validate_revision(
        self,
        decision: ReplanDecision,
        current_plan: SupervisorPlan,
        snapshot: ExecutionSnapshot,
    ) -> str | None:
        revised_plan = decision.revised_plan
        if revised_plan is None:
            return "缺少 revised_plan"

        expected_revision = current_plan.revision + 1
        if revised_plan.revision != expected_revision:
            return (
                f"版本错误：revised_plan.revision 应为 {expected_revision}，"
                f"实际为 {revised_plan.revision}"
            )

        if revised_plan.parent_revision != current_plan.revision:
            return (
                f"父版本错误：parent_revision 应为 {current_plan.revision}，"
                f"实际为 {revised_plan.parent_revision}"
            )

        return None

    def _validate_preserved_steps(
        self,
        decision: ReplanDecision,
        current_plan: SupervisorPlan,
        snapshot: ExecutionSnapshot,
    ) -> str | None:
        revised_plan = decision.revised_plan
        if revised_plan is None:
            return "缺少 revised_plan"

        current_steps = {
            step.step_id: step
            for step in current_plan.steps
        }
        revised_steps = {
            step.step_id: step
            for step in revised_plan.steps
        }

        for completed_step_id in snapshot.completed_steps:
            current_step = current_steps.get(completed_step_id)
            revised_step = revised_steps.get(completed_step_id)

            if current_step is None:
                return f"快照包含当前计划不存在的成功步骤：{completed_step_id}"

            if revised_step is None:
                return f"新版计划缺少已成功步骤：{completed_step_id}"

            if revised_step.agent_name != current_step.agent_name:
                return f"已成功步骤 agent_name 被修改：{completed_step_id}"

            if revised_step.depends_on != current_step.depends_on:
                return f"已成功步骤 depends_on 被修改：{completed_step_id}"

            if revised_step.input_source != current_step.input_source:
                return f"已成功步骤 input_source 被修改：{completed_step_id}"

            if revised_step.on_failure != current_step.on_failure:
                return f"已成功步骤 on_failure 被修改：{completed_step_id}"

        llm_preserved = set(decision.preserved_step_ids)
        expected_preserved = set(snapshot.completed_steps.keys())
        if llm_preserved and llm_preserved != expected_preserved:
            return (
                "preserved_step_ids 与已成功步骤不一致："
                f"expected={sorted(expected_preserved)}, actual={sorted(llm_preserved)}"
            )

        return None

    def _validate_failed_steps_replaced(
        self,
        decision: ReplanDecision,
        current_plan: SupervisorPlan,
        snapshot: ExecutionSnapshot,
    ) -> str | None:
        revised_plan = decision.revised_plan
        if revised_plan is None:
            return "缺少 revised_plan"

        revised_step_ids = {step.step_id for step in revised_plan.steps}
        failed_step_ids = set(snapshot.failed_steps.keys())

        for failed_step_id in failed_step_ids:
            if failed_step_id in revised_step_ids:
                return f"失败步骤不能出现在新版计划中：{failed_step_id}"

        replaced_step_ids = set(decision.replaced_step_ids)
        unknown_replaced = replaced_step_ids - failed_step_ids
        if unknown_replaced:
            return f"replaced_step_ids 包含非失败步骤：{sorted(unknown_replaced)}"

        return None

    def _validate_agents(
        self,
        decision: ReplanDecision,
        current_plan: SupervisorPlan,
        snapshot: ExecutionSnapshot,
    ) -> str | None:
        revised_plan = decision.revised_plan
        if revised_plan is None:
            return "缺少 revised_plan"

        allowed_agents = set(self._available_agents())

        for step in revised_plan.steps:
            if step.agent_name == "supervisor_agent":
                return "Replanner 不允许计划调用 supervisor_agent"

            if step.agent_name not in allowed_agents:
                return f"新版计划包含未注册 Agent：{step.agent_name}"

        return None

    def _validate_selected_agents(
        self,
        decision: ReplanDecision,
        current_plan: SupervisorPlan,
        snapshot: ExecutionSnapshot,
    ) -> str | None:
        revised_plan = decision.revised_plan
        if revised_plan is None:
            return "缺少 revised_plan"

        expected = list(dict.fromkeys(step.agent_name for step in revised_plan.steps))
        if revised_plan.selected_agents != expected:
            return (
                "selected_agents 与 steps.agent_name 不一致："
                f"expected={expected}, actual={revised_plan.selected_agents}"
            )

        return None

    def _validate_budget(
        self,
        decision: ReplanDecision,
        current_plan: SupervisorPlan,
        snapshot: ExecutionSnapshot,
    ) -> str | None:
        revised_plan = decision.revised_plan
        if revised_plan is None:
            return "缺少 revised_plan"

        completed_step_ids = set(snapshot.completed_steps.keys())
        remaining_steps = [
            step
            for step in revised_plan.steps
            if step.step_id not in completed_step_ids
        ]

        if len(remaining_steps) > snapshot.remaining_step_budget:
            return (
                "新版计划剩余步骤超过预算："
                f"{len(remaining_steps)}/{snapshot.remaining_step_budget}"
            )

        return None

    def _validate_acyclic(
        self,
        decision: ReplanDecision,
        current_plan: SupervisorPlan,
        snapshot: ExecutionSnapshot,
    ) -> str | None:
        revised_plan = decision.revised_plan
        if revised_plan is None:
            return "缺少 revised_plan"

        graph = {
            step.step_id: step.depends_on
            for step in revised_plan.steps
        }
        step_ids = set(graph.keys())

        for step_id, dependencies in graph.items():
            for dep in dependencies:
                if dep not in step_ids:
                    return f"步骤 {step_id} 依赖不存在的步骤：{dep}"

        visiting = set()
        visited = set()

        def visit(step_id: str) -> bool:
            if step_id in visiting:
                return False
            if step_id in visited:
                return True

            visiting.add(step_id)
            for dep in graph[step_id]:
                if not visit(dep):
                    return False
            visiting.remove(step_id)
            visited.add(step_id)
            return True

        for step_id in step_ids:
            if not visit(step_id):
                return "新版计划存在循环依赖"

        return None
