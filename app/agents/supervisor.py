from app.agents.base import BaseAgent
from app.core.schemas import (
    AgentContext,
    AgentResult,
    AgentTask,
    PlanStep,
    SupervisorSummary,
    SupervisorPlan,
)
from app.harness.guardrails import PlanGuardrail


class SupervisorAgent(BaseAgent):
    name = "supervisor_agent"
    description = "负责分析用户请求并调度多个专业智能体"

    def __init__(
        self,
        registry,
        runner,
        plan_executor=None,
        llm_client=None,
        llm_runner=None,
    ):
        self.registry = registry
        self.runner = runner
        self.plan_executor = plan_executor
        self.llm_client = llm_client
        self.llm_runner = llm_runner
        self.plan_guardrail = PlanGuardrail()

    def plan(self, task: str) -> SupervisorPlan:
        return self._plan_by_keywords(task)

    def plan_task(
        self,
        task: AgentTask,
        context: AgentContext,
    ) -> SupervisorPlan:
        if task.intent_hint:
            return self._plan_by_intent_hint(task)

        llm_plan = self._plan_by_llm(task, context)

        if llm_plan is not None:
            return llm_plan

        return self._plan_by_keywords(task.content)

    def _plan_by_intent_hint(self, task: AgentTask) -> SupervisorPlan:
        intent = task.intent_hint

        if intent == "checkin":
            return self._build_plan(
                agents=["checkin_agent"],
                reason="专用打卡接口提供 checkin 意图，使用确定性打卡计划",
                max_steps=1,
                on_failure={"checkin_agent": "abort"},
            )

        if intent == "progress":
            return self._build_plan(
                agents=["progress_agent"],
                reason="专用进度接口提供 progress 意图，使用确定性进度分析计划",
                max_steps=1,
            )

        if intent == "weekly_review":
            return self._build_plan(
                agents=[
                    "progress_agent",
                    "nutrition_agent",
                    "workout_agent",
                    "weekly_review_agent",
                ],
                reason="专用周复盘意图，先计算进度，再生成饮食和运动候选调整，最后评价上一计划并生成下一版干预方案",
                dependencies={
                    "weekly_review_agent": [
                        "progress_agent",
                        "nutrition_agent",
                        "workout_agent",
                    ]
                },
                max_steps=4,
                on_failure={
                    "progress_agent": "replan",
                    "weekly_review_agent": "abort",
                },
            )

        if intent == "nutrition":
            return self._build_plan(
                agents=["nutrition_agent"],
                reason="专用饮食意图，使用确定性饮食分析计划",
                max_steps=1,
            )

        if intent == "workout":
            return self._build_plan(
                agents=["workout_agent"],
                reason="专用运动意图，使用确定性运动规划计划",
                max_steps=1,
            )

        return self._plan_by_keywords(task.content)

    def _plan_by_llm(
        self,
        task: AgentTask,
        context: AgentContext,
    ) -> SupervisorPlan | None:
        if self.llm_client is None or self.llm_runner is None:
            return None

        system_prompt = (
            "你是 LifeCut 的多 Agent 调度规划器。"
            "你只能输出 JSON，不要输出 Markdown。"
            "可用 agent_name 只有：nutrition_agent、workout_agent、"
            "checkin_agent、progress_agent、weekly_review_agent。"
            "输出必须包含 selected_agents、steps、dependencies、reason、max_steps。"
            "steps 中每个元素必须包含 step_id、agent_name、input_source、depends_on、on_failure。"
            "当上游信息收集步骤失败但可通过补充信息恢复时，on_failure 使用 replan。"
            "最终产出步骤失败时使用 abort。普通建议类步骤失败可使用 continue。"
        )

        packet = context.context_packet or {}
        task_packet = packet.get(
            "task",
            {"content": task.content, "constraints": task.constraints},
        )
        safety_constraints = packet.get("safety_constraints", [])
        profile_summary = packet.get("profile", {})
        previous_plan = packet.get("previous_plan", {})
        progress = packet.get("progress", {})

        user_prompt = (
            f"用户任务：{task_packet.get('content', task.content)}\n"
            f"任务约束：{task_packet.get('constraints', {})}\n"
            f"用户目标摘要：{profile_summary.get('goal')}\n"
            f"安全约束：{safety_constraints}\n"
            f"当前计划摘要：{previous_plan}\n"
            f"最新进度摘要：{progress.get('summary') if isinstance(progress, dict) else None}\n"
            "请生成适合该任务的 SupervisorPlan JSON。"
            "如果是周复盘，必须先执行 progress_agent、nutrition_agent、workout_agent，"
            "再执行 weekly_review_agent。"
        )

        llm_result = self.llm_runner.generate(
            client=self.llm_client,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            parent_trace_id=context.current_trace_id,
            request_id=context.request_id,
            metadata={
                "called_by": self.name,
                "purpose": "supervisor_planning",
                "operation_id": f"{context.run_id}:supervisor_planning",
            },
        )

        if not llm_result.success or not llm_result.text.strip():
            return None

        try:
            plan = SupervisorPlan.model_validate_json(llm_result.text)
        except Exception:
            return None

        return self._normalize_plan(plan)

    def _plan_by_keywords(self, task: str) -> SupervisorPlan:
        task_lower = task.lower()

        has_food_keyword = any(word in task_lower for word in ["饮食", "吃", "热量", "餐", "早餐", "午餐", "晚餐"])
        has_exercise_keyword = any(word in task_lower for word in ["运动", "训练", "跑步", "健身"])
        has_progress_keyword = any(
            word in task_lower
            for word in ["趋势", "进度", "变化", "复盘", "最近效果", "平台期"]
        )
        has_checkin_keyword = any(word in task_lower for word in ["打卡", "今天", "记录", "体重"])
        has_weekly_review_keyword = any(
            word in task_lower
            for word in ["周报", "周复盘", "本周总结", "下周计划"]
        )

        # 先基础路由
        if has_weekly_review_keyword:
            return self._build_plan(
                agents=[
                    "progress_agent",
                    "nutrition_agent",
                    "workout_agent",
                    "weekly_review_agent",
                ],
                reason="用户请求每周复盘，先计算进度，再生成饮食和运动候选调整，最后评价上一计划并生成下一版干预方案",
                dependencies={
                    "weekly_review_agent": [
                        "progress_agent",
                        "nutrition_agent",
                        "workout_agent",
                    ]
                },
                max_steps=4,
                on_failure={
                    "progress_agent": "replan",
                    "weekly_review_agent": "abort",
                },
            )
        elif has_progress_keyword:
            return self._build_plan(
                agents=["progress_agent"],
                reason="用户提问包含进度、趋势或复盘相关关键词，仅调用进度分析智能体",
                max_steps=1,
            )
        elif has_food_keyword and not has_exercise_keyword and not has_checkin_keyword:
            return self._build_plan(
                agents=["nutrition_agent"],
                reason="用户提问包含饮食相关关键词，仅调用饮食分析智能体",
                max_steps=1,
            )
        elif has_exercise_keyword and not has_food_keyword and not has_checkin_keyword:
            return self._build_plan(
                agents=["workout_agent"],
                reason="用户提问包含运动训练相关关键词，仅调用运动规划智能体",
                max_steps=1,
            )
        elif has_checkin_keyword:
            # 命中打卡，必选打卡agent，同时附带命中的饮食/运动agent
            selected_agents = ["checkin_agent"]
            if has_food_keyword:
                selected_agents.append("nutrition_agent")
            if has_exercise_keyword:
                selected_agents.append("workout_agent")
            return self._build_plan(
                agents=selected_agents,
                reason="检测到打卡记录类需求，自动调用打卡模块并附带相关饮食/运动分析",
                max_steps=len(selected_agents),
                on_failure={"checkin_agent": "abort"},
            )
        else:
            return self._build_plan(
                agents=["nutrition_agent", "workout_agent"],
                reason="未明确单一主题或同时包含饮食+运动内容，自动同时调用两个智能体",
                max_steps=2,
            )

    def _build_plan(
        self,
        agents: list[str],
        reason: str,
        dependencies: dict[str, list[str]] | None = None,
        max_steps: int | None = None,
        on_failure: dict[str, str] | None = None,
    ) -> SupervisorPlan:
        dependencies = dependencies or {}
        on_failure = on_failure or {}
        agent_to_step_id = {
            agent_name: f"step_{index}_{agent_name}"
            for index, agent_name in enumerate(agents)
        }

        steps = []
        plan_dependencies = {}

        for agent_name in agents:
            depends_on_agents = dependencies.get(agent_name, [])
            depends_on_steps = [
                agent_to_step_id[dep]
                for dep in depends_on_agents
                if dep in agent_to_step_id
            ]
            step_id = agent_to_step_id[agent_name]
            plan_dependencies[step_id] = depends_on_steps

            steps.append(
                PlanStep(
                    step_id=step_id,
                    agent_name=agent_name,
                    input_source="task.content",
                    depends_on=depends_on_steps,
                    on_failure=on_failure.get(agent_name, "continue"),
                )
            )

        return SupervisorPlan(
            selected_agents=agents,
            steps=steps,
            dependencies=plan_dependencies,
            reason=reason,
            max_steps=max_steps or len(steps),
        )

    def _normalize_plan(self, plan: SupervisorPlan) -> SupervisorPlan:
        valid_agents = {
            "nutrition_agent",
            "workout_agent",
            "checkin_agent",
            "progress_agent",
            "weekly_review_agent",
        }
        steps = [
            step
            for step in plan.steps
            if step.agent_name in valid_agents
        ]

        if not steps and plan.selected_agents:
            return self._build_plan(
                agents=[
                    agent
                    for agent in plan.selected_agents
                    if agent in valid_agents
                ],
                reason=plan.reason,
                max_steps=plan.max_steps,
            )

        selected_agents = [
            step.agent_name
            for step in steps
        ]
        step_ids = {
            step.step_id
            for step in steps
        }

        normalized_steps = [
            PlanStep(
                step_id=step.step_id,
                agent_name=step.agent_name,
                input_source=step.input_source,
                depends_on=[
                    dep
                    for dep in step.depends_on
                    if dep in step_ids
                ],
                on_failure=step.on_failure,
            )
            for step in steps
        ]

        return SupervisorPlan(
            selected_agents=selected_agents,
            steps=normalized_steps,
            dependencies={
                step.step_id: step.depends_on
                for step in normalized_steps
            },
            reason=plan.reason,
            max_steps=min(plan.max_steps, len(normalized_steps) or 1),
        )

    def run(self, task: str, context: AgentContext) -> AgentResult:
        task_data = context.memory.get("_current_agent_task")
        if task_data:
            agent_task = AgentTask.model_validate(task_data)
        else:
            agent_task = AgentTask(
                content=task,
                source="legacy",
            )

        # 生成调度方案
        plan = self.plan_task(agent_task, context)
        plan_guardrail_res = self.plan_guardrail.check(plan)

        if not plan_guardrail_res.passed:
            return AgentResult(
                agent_name=self.name,
                success=False,
                message="调度计划安全校验失败",
                data={
                    "plan": plan.model_dump(),
                    "plan_guardrail": plan_guardrail_res.model_dump(),
                },
                error="；".join(plan_guardrail_res.violations),
                request_id=context.request_id,
            )

        # 存入memory供runner写入trace metadata
        try:
            context.memory["last_supervisor_plan"] = {
                **plan.model_dump(),
                "guardrail": plan_guardrail_res.model_dump(),
            }
        except AttributeError:
            context.memory["last_supervisor_plan"] = plan.dict()

        if self.plan_executor is None:
            raise RuntimeError("SupervisorAgent 缺少 PlanExecutor")

        execution = self.plan_executor.execute(
            plan=plan,
            task=agent_task,
            context=context,
        )

        final_message = "\n\n".join(execution["messages"])

        # 组装汇总对象
        summary = SupervisorSummary(
            plan=plan,
            results=execution["step_results"],
            final_message=final_message,
        )

        # 封装顶层返回
        return AgentResult(
            agent_name=self.name,
            success=execution["success"],
            message=final_message,
            data={
                "summary": summary.model_dump(),
                "execution": execution,
            },
            request_id=context.request_id,
        )
