import copy
from concurrent.futures import ThreadPoolExecutor, as_completed

from app.core.schemas import AgentContext, AgentResult, AgentTask, SupervisorPlan, PlanStep
from app.core.runtime import EventEmitter, ExecutionPolicy


class PlanExecutor:
    def __init__(
        self,
        registry,
        runner,
        policy: ExecutionPolicy | None = None,
        checkpoint_store=None,
        event_emitter: EventEmitter | None = None,
    ):
        self.registry = registry
        self.runner = runner
        self.policy = policy or ExecutionPolicy()
        self.checkpoint_store = checkpoint_store
        self.event_emitter = event_emitter or EventEmitter()

    def execute(
        self,
        plan: SupervisorPlan,
        task: AgentTask,
        context: AgentContext,
    ) -> dict:
        step_results: dict[str, dict] = {}
        result_messages: list[str] = []
        executed_count = 0
        skipped_steps: set[str] = set()
        workflow_state = {
            "task": task.model_dump(),
            "plan": plan.model_dump(),
            "completed_steps": {},
            "failed_steps": {},
            "skipped_steps": [],
        }

        checkpoint = self._load_checkpoint(context.request_id)
        if checkpoint:
            loaded_state = checkpoint.get("workflow_state", {})
            workflow_state.update(loaded_state)
            step_results.update(
                workflow_state.get("completed_steps", {})
            )

        steps_by_id = {
            step.step_id: step
            for step in plan.steps
        }
        pending = {
            step_id: step
            for step_id, step in steps_by_id.items()
            if step_id not in step_results
        }

        while pending and executed_count < plan.max_steps:
            ready_steps = [
                step
                for step in pending.values()
                if all(dep in step_results for dep in step.depends_on)
                and not any(dep in skipped_steps for dep in step.depends_on)
            ]

            if not ready_steps:
                break

            batch_limit = plan.max_steps - executed_count
            ready_steps = ready_steps[:batch_limit]

            for step in ready_steps:
                self._save_checkpoint(
                    request_id=context.request_id,
                    current_step=step.step_id,
                    workflow_state=workflow_state,
                    status="running",
                )

            batch_results = self._execute_batch(
                steps=ready_steps,
                task=task,
                context=context,
            )

            for step in ready_steps:
                pending.pop(step.step_id, None)
                executed_count += 1

                sub_result = batch_results[step.step_id]
                step_results[step.step_id] = sub_result.model_dump()
                workflow_state.setdefault("completed_steps", {})

                context.memory.setdefault("_plan_state", {})
                context.memory["_plan_state"][step.step_id] = sub_result.model_dump()

                if sub_result.success:
                    result_messages.append(sub_result.message)
                    workflow_state["completed_steps"][step.step_id] = sub_result.model_dump()
                    self._save_checkpoint(
                        request_id=context.request_id,
                        current_step=step.step_id,
                        workflow_state=workflow_state,
                        status="running",
                    )
                else:
                    result_messages.append(
                        f"{step.agent_name} 执行失败：{sub_result.error}"
                    )
                    workflow_state.setdefault("failed_steps", {})
                    workflow_state["failed_steps"][step.step_id] = sub_result.model_dump()
                    self._save_checkpoint(
                        request_id=context.request_id,
                        current_step=step.step_id,
                        workflow_state=workflow_state,
                        status="failed",
                    )

                    if step.on_failure == "abort":
                        pending.clear()
                        break

                    if step.on_failure == "skip_dependents":
                        skipped_steps.update(
                            self._collect_dependents(
                                failed_step_id=step.step_id,
                                steps_by_id=steps_by_id,
                            )
                        )

            for step_id in list(skipped_steps):
                pending.pop(step_id, None)
            workflow_state["skipped_steps"] = list(skipped_steps)

        success = (
            len(step_results) > 0
            and all(item.get("success", False) for item in step_results.values())
        )

        self._save_checkpoint(
            request_id=context.request_id,
            current_step=None,
            workflow_state=workflow_state,
            status="completed" if success else "failed",
        )

        return {
            "step_results": step_results,
            "messages": result_messages,
            "success": success,
        }

    def _execute_batch(
        self,
        steps: list[PlanStep],
        task: AgentTask,
        context: AgentContext,
    ) -> dict[str, AgentResult]:
        if len(steps) == 1:
            step = steps[0]
            return {
                step.step_id: self._execute_step(
                    step=step,
                    task=task,
                    context=context,
                )
            }

        results: dict[str, AgentResult] = {}

        with ThreadPoolExecutor(max_workers=len(steps)) as executor:
            futures = {}
            for step in steps:
                step_context = AgentContext(
                    user_profile=context.user_profile,
                    memory=copy.deepcopy(context.memory),
                    current_trace_id=context.current_trace_id,
                    request_id=context.request_id,
                )
                future = executor.submit(
                    self._execute_step,
                    step,
                    task,
                    step_context,
                )
                futures[future] = (step, step_context)

            step_contexts: dict[str, AgentContext] = {}
            for future in as_completed(futures):
                step, step_context = futures[future]
                results[step.step_id] = future.result()
                step_contexts[step.step_id] = step_context

        for step in steps:
            step_context = step_contexts[step.step_id]
            context.memory.update(step_context.memory)

        return results

    def _execute_step(
        self,
        step: PlanStep,
        task: AgentTask,
        context: AgentContext,
    ) -> AgentResult:
        sub_agent = self.registry.get(step.agent_name)

        return self.runner.run(
            task=task.content,
            agent=sub_agent,
            context=context,
            parent_trace_id=context.current_trace_id,
            metadata={
                "called_by": "supervisor_agent",
                "step_id": step.step_id,
                "depends_on": step.depends_on,
                "input_source": step.input_source,
            },
        )

    def _collect_dependents(
        self,
        failed_step_id: str,
        steps_by_id: dict[str, PlanStep],
    ) -> set[str]:
        dependents: set[str] = set()

        changed = True
        while changed:
            changed = False
            for step in steps_by_id.values():
                if step.step_id in dependents:
                    continue

                if failed_step_id in step.depends_on or any(
                    dep in dependents for dep in step.depends_on
                ):
                    dependents.add(step.step_id)
                    changed = True

        return dependents

    def _load_checkpoint(
        self,
        request_id: str | None,
    ) -> dict | None:
        if self.checkpoint_store is None or not request_id:
            return None

        checkpoint = self.checkpoint_store.load_checkpoint(request_id)
        if checkpoint is None:
            return None

        if checkpoint.get("status") not in {"running", "failed"}:
            return None

        return checkpoint

    def _save_checkpoint(
        self,
        request_id: str | None,
        current_step: str | None,
        workflow_state: dict,
        status: str,
    ) -> None:
        if self.checkpoint_store is None or not request_id:
            return

        self.checkpoint_store.save_checkpoint(
            request_id=request_id,
            current_step=current_step,
            workflow_state=workflow_state,
            status=status,
        )
