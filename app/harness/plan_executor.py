import copy
import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.core.errors import CheckpointIdentityMismatch, PolicyViolationError
from app.core.schemas import (
    AgentContext,
    AgentResult,
    AgentTask,
    ExecutionSnapshot,
    PlanStep,
    ReplanDecision,
    ReplanTrigger,
    SupervisorPlan,
)
from app.core.runtime import EventEmitter, ExecutionPolicy
from app.harness.context_builder import ContextBuilder
from app.harness.state_merge import MergePolicy, StatePatchApplier, StatePatchBuilder


@dataclass
class _ExecutionState:
    active_plan: SupervisorPlan
    completed_steps: dict[str, dict] = field(default_factory=dict)
    failed_attempts: dict[str, dict] = field(default_factory=dict)
    skipped_steps: set[str] = field(default_factory=set)
    messages: list[str] = field(default_factory=list)
    total_executed_steps: int = 0
    replan_count: int = 0
    plan_history: list[dict] = field(default_factory=list)
    replan_history: list[dict] = field(default_factory=list)
    pending_approval: dict | None = None


@dataclass
class _RevisionOutcome:
    trigger: ReplanTrigger | None = None
    executed_count: int = 0
    terminal: bool = False


class PlanExecutor:
    WORKFLOW_SCHEMA_VERSION = 1

    def __init__(
        self,
        registry,
        runner,
        policy: ExecutionPolicy | None = None,
        checkpoint_store=None,
        event_emitter: EventEmitter | None = None,
        context_builder: ContextBuilder | None = None,
        replanner=None,
        max_replans: int = 2,
        max_total_steps: int = 8,
        require_replan_approval: bool = False,
    ):
        self.registry = registry
        self.runner = runner
        self.policy = policy or ExecutionPolicy()
        self.checkpoint_store = checkpoint_store
        self.event_emitter = event_emitter or EventEmitter()
        self.context_builder = context_builder or ContextBuilder()
        self.replanner = replanner
        self.max_replans = max_replans
        self.max_total_steps = max_total_steps
        self.require_replan_approval = require_replan_approval
        self.patch_builder = StatePatchBuilder()
        self.patch_applier = StatePatchApplier(
            merge_policy=MergePolicy.MERGE,
        )

    def execute(
        self,
        plan: SupervisorPlan,
        task: AgentTask,
        context: AgentContext,
    ) -> dict:
        task.metadata["user_id"] = context.user_profile.user_id
        task.metadata["task_fingerprint"] = self._task_fingerprint(
            task=task,
            user_id=context.user_profile.user_id,
        )

        existing_checkpoint = self._load_checkpoint_any(
            run_id=context.run_id,
            user_id=context.user_profile.user_id,
            task_fingerprint=task.metadata["task_fingerprint"],
        )
        if existing_checkpoint is not None:
            status = existing_checkpoint.get("status")
            if status == "waiting_approval":
                return self._waiting_approval_result(existing_checkpoint)
            if status == "rejected":
                return self._rejected_result(existing_checkpoint)

        state = self._load_state(
            initial_plan=plan,
            task=task,
            context=context,
        )
        workflow_state = self._workflow_state(
            task=task,
            state=state,
        )

        while True:
            outcome = self._execute_revision(
                plan=state.active_plan,
                task=task,
                context=context,
                state=state,
                workflow_state=workflow_state,
            )
            workflow_state = self._workflow_state(
                task=task,
                state=state,
            )

            if outcome.trigger is None:
                break

            if self.replanner is None:
                self._emit_replan_event(
                    "replan_rejected",
                    context=context,
                    trigger=outcome.trigger,
                    old_revision=state.active_plan.revision,
                    decision_reason="未配置 Replanner",
                    remaining_step_budget=self.max_total_steps - state.total_executed_steps,
                )
                break

            if state.replan_count >= self.max_replans:
                self._emit_replan_event(
                    "replan_budget_exhausted",
                    context=context,
                    trigger=outcome.trigger,
                    old_revision=state.active_plan.revision,
                    decision_reason="超过最大 replan 次数",
                    remaining_step_budget=self.max_total_steps - state.total_executed_steps,
                )
                break

            if state.total_executed_steps >= self.max_total_steps:
                self._emit_replan_event(
                    "replan_budget_exhausted",
                    context=context,
                    trigger=outcome.trigger,
                    old_revision=state.active_plan.revision,
                    decision_reason="超过最大总步骤预算",
                    remaining_step_budget=0,
                )
                break

            snapshot = self._build_snapshot(
                task=task,
                context=context,
                state=state,
                trigger=outcome.trigger,
            )

            self._emit_replan_event(
                "replan_triggered",
                context=context,
                trigger=outcome.trigger,
                old_revision=state.active_plan.revision,
                decision_reason=outcome.trigger.reason,
                remaining_step_budget=snapshot.remaining_step_budget,
            )
            self._emit_replan_event(
                "replan_started",
                context=context,
                trigger=outcome.trigger,
                old_revision=state.active_plan.revision,
                new_revision=state.active_plan.revision + 1,
                remaining_step_budget=snapshot.remaining_step_budget,
            )

            decision = self.replanner.replan(
                current_plan=state.active_plan,
                task=task,
                context=self._with_trace_parent(
                    context=context,
                    parent_trace_id=f"{context.run_id}:replan:{state.active_plan.revision + 1}",
                ),
                snapshot=snapshot,
            )

            if not decision.should_replan or decision.revised_plan is None:
                self._emit_replan_event(
                    "replan_rejected",
                    context=context,
                    trigger=outcome.trigger,
                    old_revision=state.active_plan.revision,
                    decision_reason=decision.reason,
                    remaining_step_budget=snapshot.remaining_step_budget,
                )
                state.replan_history.append(
                    self._replan_history_item(
                        trigger=outcome.trigger,
                        decision_reason=decision.reason,
                        old_revision=state.active_plan.revision,
                        new_revision=None,
                    )
                )
                break

            old_revision = state.active_plan.revision
            if self.require_replan_approval:
                approval_result = self._pause_for_replan_approval(
                    task=task,
                    context=context,
                    state=state,
                    trigger=outcome.trigger,
                    decision=decision,
                    snapshot=snapshot,
                    old_revision=old_revision,
                )
                return approval_result

            state.active_plan = decision.revised_plan
            state.replan_count += 1
            state.plan_history.append(state.active_plan.model_dump())
            state.replan_history.append(
                self._replan_history_item(
                    trigger=outcome.trigger,
                    decision_reason=decision.reason,
                    old_revision=old_revision,
                    new_revision=state.active_plan.revision,
                )
            )
            active_step_ids = {step.step_id for step in state.active_plan.steps}
            state.skipped_steps = {
                step_id
                for step_id in state.skipped_steps
                if step_id in active_step_ids
            }

            self._emit_replan_event(
                "replan_accepted",
                context=context,
                trigger=outcome.trigger,
                old_revision=old_revision,
                new_revision=state.active_plan.revision,
                decision_reason=decision.reason,
                remaining_step_budget=snapshot.remaining_step_budget,
            )
            self._save_checkpoint(
                run_id=context.run_id,
                request_id=context.request_id,
                current_step=None,
                workflow_state=self._workflow_state(task=task, state=state),
                status="running",
            )

        success = self._is_success(state)
        self._save_checkpoint(
            run_id=context.run_id,
            request_id=context.request_id,
            current_step=None,
            workflow_state=self._workflow_state(task=task, state=state),
            status="completed" if success else "failed",
        )

        return {
            "step_results": state.completed_steps,
            "messages": state.messages,
            "success": success,
            "status": "completed" if success else "failed",
            "run_id": context.run_id,
            "final_plan": state.active_plan.model_dump(),
            "plan_revision": state.active_plan.revision,
            "replan_count": state.replan_count,
            "completed_steps": state.completed_steps,
            "failed_attempts": state.failed_attempts,
            "replan_history": state.replan_history,
        }

    def resolve_approval(
        self,
        run_id: str,
        approval_id: str,
        decision: str,
        context: AgentContext,
    ) -> dict:
        checkpoint = self._load_checkpoint_any(
            run_id=run_id,
            user_id=context.user_profile.user_id,
            task_fingerprint=None,
            allow_unknown_task=True,
        )
        if checkpoint is None:
            raise PolicyViolationError(f"未找到待审批工作流：{run_id}")

        workflow_state = checkpoint.get("workflow_state", {})
        pending_approval = workflow_state.get("pending_approval")
        if not pending_approval or pending_approval.get("approval_id") != approval_id:
            raise PolicyViolationError("approval_id 不存在或不属于该 run")

        approval_state = pending_approval.get("decision") or "pending"
        checkpoint_status = checkpoint.get("status")

        if approval_state == "completed" or checkpoint_status == "completed":
            if decision == "approve":
                return self._state_result(
                    workflow_state=workflow_state,
                    status=checkpoint_status,
                )
            raise PolicyViolationError("该审批已完成，不能再拒绝")

        if approval_state in {
            "approved_pending_resume",
            "running",
            "resume_failed",
        } or checkpoint_status in {
            "approved_pending_resume",
            "running",
            "resume_failed",
        }:
            if decision == "approve":
                return self._resume_approved_workflow(
                    checkpoint=checkpoint,
                    context=context,
                )
            raise PolicyViolationError("该审批已批准，不能再拒绝")

        if approval_state == "rejected" or checkpoint_status == "rejected":
            if decision == "reject":
                return self._rejected_result(checkpoint)
            raise PolicyViolationError("该审批已拒绝，不能再次批准")

        if checkpoint_status != "waiting_approval":
            raise PolicyViolationError("当前工作流不处于 waiting_approval 状态")

        resolved_at = datetime.now(timezone.utc).isoformat()
        if decision == "reject":
            pending_approval["decision"] = "rejected"
            pending_approval["resolved_at"] = resolved_at
            workflow_state["pending_approval"] = pending_approval
            updated = self.checkpoint_store.compare_and_update_checkpoint(
                run_id=run_id,
                expected_version=checkpoint["version"],
                expected_status="waiting_approval",
                request_id=context.request_id,
                workflow_state=workflow_state,
                status="rejected",
            )
            if not updated:
                return self.resolve_approval(
                    run_id=run_id,
                    approval_id=approval_id,
                    decision=decision,
                    context=context,
                )

            self.event_emitter.emit(
                "approval_rejected",
                request_id=context.request_id,
                trace_id=f"{run_id}:approval:{approval_id}:rejected",
                parent_trace_id=context.current_trace_id,
                name="approval",
                kind="approval",
                metadata={
                    "run_id": run_id,
                    "approval_id": approval_id,
                    "decision_reason": pending_approval.get("decision_reason"),
                },
            )
            return self._state_result(workflow_state=workflow_state, status="rejected")

        if decision != "approve":
            raise PolicyViolationError("审批决策只支持 approve/reject")

        proposed_plan = SupervisorPlan.model_validate(
            pending_approval["proposed_plan"]
        )
        pending_approval["decision"] = "approved_pending_resume"
        pending_approval["resolved_at"] = resolved_at
        workflow_state["pending_approval"] = pending_approval
        workflow_state["active_plan"] = proposed_plan.model_dump()
        workflow_state["replan_count"] = workflow_state.get("replan_count", 0) + 1
        workflow_state.setdefault("plan_history", []).append(proposed_plan.model_dump())
        workflow_state.setdefault("replan_history", []).append(
            self._replan_history_item(
                trigger=ReplanTrigger.model_validate(pending_approval["trigger"]),
                decision_reason=pending_approval.get("decision_reason", "approved"),
                old_revision=pending_approval["old_revision"],
                new_revision=proposed_plan.revision,
            )
        )
        workflow_state["plan_revision"] = proposed_plan.revision

        updated = self.checkpoint_store.compare_and_update_checkpoint(
            run_id=run_id,
            expected_version=checkpoint["version"],
            expected_status="waiting_approval",
            request_id=context.request_id,
            workflow_state=workflow_state,
            status="approved_pending_resume",
        )
        if not updated:
            return self.resolve_approval(
                run_id=run_id,
                approval_id=approval_id,
                decision=decision,
                context=context,
            )

        self.event_emitter.emit(
            "approval_approved",
            request_id=context.request_id,
            trace_id=f"{run_id}:approval:{approval_id}:approved",
            parent_trace_id=context.current_trace_id,
            name="approval",
            kind="approval",
            metadata={
                "run_id": run_id,
                "approval_id": approval_id,
                "old_revision": pending_approval["old_revision"],
                "new_revision": proposed_plan.revision,
            },
        )
        return self._resume_approved_workflow(
            checkpoint=self._load_checkpoint_any(
                run_id=run_id,
                user_id=context.user_profile.user_id,
                task_fingerprint=None,
                allow_unknown_task=True,
            ),
            context=context,
        )

    def _resume_approved_workflow(
        self,
        checkpoint: dict,
        context: AgentContext,
    ) -> dict:
        run_id = checkpoint["run_id"]
        workflow_state = checkpoint.get("workflow_state", {})
        pending_approval = workflow_state.get("pending_approval") or {}
        approval_id = pending_approval.get("approval_id")
        proposed_plan = SupervisorPlan.model_validate(
            pending_approval["proposed_plan"]
        )

        if pending_approval.get("decision") == "running" or checkpoint.get("status") == "running":
            return self._state_result(
                workflow_state=workflow_state,
                status="running",
            )

        if pending_approval.get("decision") == "completed" or checkpoint.get("status") == "completed":
            return self._state_result(
                workflow_state=workflow_state,
                status=checkpoint.get("status", "completed"),
            )

        if pending_approval.get("decision") == "rejected" or checkpoint.get("status") == "rejected":
            return self._rejected_result(checkpoint)

        if pending_approval.get("decision") not in {
            "approved_pending_resume",
            "resume_failed",
        } and checkpoint.get("status") not in {
            "approved_pending_resume",
            "resume_failed",
        }:
            raise PolicyViolationError("当前审批状态不可恢复")

        resume_attempt_id = str(uuid.uuid4())
        pending_approval["decision"] = "running"
        pending_approval["resume_attempt_id"] = resume_attempt_id
        workflow_state["pending_approval"] = pending_approval
        workflow_state["active_plan"] = proposed_plan.model_dump()
        workflow_state["plan_revision"] = proposed_plan.revision

        updated = self.checkpoint_store.compare_and_update_checkpoint(
            run_id=run_id,
            expected_version=checkpoint["version"],
            expected_status=checkpoint["status"],
            request_id=context.request_id,
            workflow_state=workflow_state,
            status="running",
        )
        if not updated:
            latest = self._load_checkpoint_any(
                run_id=run_id,
                user_id=context.user_profile.user_id,
                task_fingerprint=None,
                allow_unknown_task=True,
            )
            latest_status = latest.get("status")
            if latest_status == "running":
                return self._state_result(
                    workflow_state=latest.get("workflow_state", {}),
                    status="running",
                )
            if latest_status == "completed":
                return self._state_result(
                    workflow_state=latest.get("workflow_state", {}),
                    status="completed",
                )
            if latest_status == "resume_failed":
                return self._state_result(
                    workflow_state=latest.get("workflow_state", {}),
                    status="resume_failed",
                )
            return self.resolve_approval(
                run_id=run_id,
                approval_id=approval_id,
                decision="approve",
                context=context,
            )

        self.event_emitter.emit(
            "approval_resumed",
            request_id=context.request_id,
            trace_id=f"{run_id}:approval:{approval_id}:resumed",
            parent_trace_id=f"{run_id}:approval:{approval_id}:approved",
            name="approval",
            kind="approval",
            metadata={
                "run_id": run_id,
                "approval_id": approval_id,
                "new_revision": proposed_plan.revision,
            },
        )

        task = AgentTask.model_validate(workflow_state["task"])
        context.run_id = run_id
        try:
            result = self.execute(
                plan=proposed_plan,
                task=task,
                context=context,
            )
        except Exception as exc:
            latest = self._load_checkpoint_any(
                run_id=run_id,
                user_id=context.user_profile.user_id,
                task_fingerprint=None,
                allow_unknown_task=True,
            )
            latest_state = latest.get("workflow_state", workflow_state)
            latest_approval = latest_state.get("pending_approval", pending_approval)
            latest_approval["decision"] = "resume_failed"
            latest_approval["resume_error"] = str(exc)
            latest_state["pending_approval"] = latest_approval
            self._save_checkpoint(
                run_id=run_id,
                request_id=context.request_id,
                current_step=None,
                workflow_state=latest_state,
                status="resume_failed",
            )
            return self._state_result(
                workflow_state=latest_state,
                status="resume_failed",
            )

        if result.get("status") in {"completed", "failed"}:
            latest = self._load_checkpoint_any(
                run_id=run_id,
                user_id=context.user_profile.user_id,
                task_fingerprint=None,
                allow_unknown_task=True,
            )
            latest_state = latest.get("workflow_state", workflow_state)
            latest_approval = latest_state.get("pending_approval", pending_approval)
            latest_approval["decision"] = "completed"
            latest_state["pending_approval"] = latest_approval
            self._save_checkpoint(
                run_id=run_id,
                request_id=context.request_id,
                current_step=None,
                workflow_state=latest_state,
                status=result.get("status"),
            )

        return result

    def _execute_revision(
        self,
        plan: SupervisorPlan,
        task: AgentTask,
        context: AgentContext,
        state: _ExecutionState,
        workflow_state: dict,
    ) -> _RevisionOutcome:
        plan_trace_id = f"{context.run_id}:plan:{plan.revision}"
        self.event_emitter.emit(
            "plan_revision_started",
            request_id=context.request_id,
            trace_id=plan_trace_id,
            parent_trace_id=context.current_trace_id,
            name="plan_executor",
            kind="plan",
            metadata={
                "run_id": context.run_id,
                "old_revision": plan.parent_revision,
                "new_revision": plan.revision,
                "remaining_step_budget": self.max_total_steps - state.total_executed_steps,
            },
        )

        revision_executed = 0
        trigger: ReplanTrigger | None = None
        terminal = False
        steps_by_id = {step.step_id: step for step in plan.steps}
        pending = {
            step.step_id: step
            for step in plan.steps
            if step.step_id not in state.completed_steps
            and step.step_id not in state.skipped_steps
        }

        while (
            pending
            and state.total_executed_steps < self.max_total_steps
            and revision_executed < plan.max_steps
        ):
            ready_steps = [
                step
                for step in pending.values()
                if all(dep in state.completed_steps for dep in step.depends_on)
                and not any(dep in state.skipped_steps for dep in step.depends_on)
            ]

            if not ready_steps:
                trigger = ReplanTrigger(
                    trigger_type="dependency_deadlock",
                    failed_step_id=None,
                    reason="存在 pending steps，但没有可执行的 ready steps",
                    retryable=False,
                )
                terminal = True
                break

            batch_limit = min(
                self.max_total_steps - state.total_executed_steps,
                plan.max_steps - revision_executed,
            )
            if batch_limit <= 0:
                break
            ready_steps = ready_steps[:batch_limit]

            for step in ready_steps:
                self._save_checkpoint(
                    run_id=context.run_id,
                    request_id=context.request_id,
                    current_step=step.step_id,
                    workflow_state=self._workflow_state(task=task, state=state),
                    status="running",
                )

            batch_results = self._execute_batch(
                steps=ready_steps,
                task=task,
                context=context,
                completed_results=state.completed_steps,
                plan_revision=plan.revision,
                parent_trace_id=plan_trace_id,
            )

            failed_steps: list[tuple[PlanStep, AgentResult]] = []

            for step in ready_steps:
                pending.pop(step.step_id, None)
                state.total_executed_steps += 1
                revision_executed += 1

                sub_result = batch_results[step.step_id]
                result_dict = sub_result.model_dump()
                context.memory.setdefault("_plan_state", {})
                context.memory["_plan_state"][step.step_id] = result_dict

                if sub_result.success:
                    state.completed_steps[step.step_id] = result_dict
                    state.messages.append(sub_result.message)
                else:
                    failed_key = f"{plan.revision}:{step.step_id}"
                    state.failed_attempts[failed_key] = result_dict
                    state.messages.append(
                        f"{step.agent_name} 执行失败：{sub_result.error}"
                    )
                    failed_steps.append((step, sub_result))

            for step, sub_result in failed_steps:
                if step.on_failure == "abort":
                    terminal = True
                    pending.clear()
                    break

                if step.on_failure == "skip_dependents":
                    state.skipped_steps.update(
                        self._collect_dependents(
                            failed_step_id=step.step_id,
                            steps_by_id=steps_by_id,
                        )
                    )

                if step.on_failure == "replan" and trigger is None:
                    trigger = ReplanTrigger(
                        trigger_type="step_failed",
                        failed_step_id=step.step_id,
                        reason=sub_result.error or sub_result.message,
                        retryable=True,
                    )
                    terminal = True

            for step_id in list(state.skipped_steps):
                pending.pop(step_id, None)

            self._save_checkpoint(
                run_id=context.run_id,
                request_id=context.request_id,
                current_step=None,
                workflow_state=self._workflow_state(task=task, state=state),
                status="running" if trigger is None else "failed",
            )

            if terminal:
                break

        self.event_emitter.emit(
            "plan_revision_completed",
            request_id=context.request_id,
            trace_id=f"{context.run_id}:plan:{plan.revision}:completed",
            parent_trace_id=plan_trace_id,
            name="plan_executor",
            kind="plan",
            metadata={
                "run_id": context.run_id,
                "old_revision": plan.parent_revision,
                "new_revision": plan.revision,
                "trigger_type": trigger.trigger_type if trigger else None,
                "failed_step_id": trigger.failed_step_id if trigger else None,
                "remaining_step_budget": self.max_total_steps - state.total_executed_steps,
            },
        )

        if pending and revision_executed >= plan.max_steps:
            self.event_emitter.emit(
                "plan_revision_budget_exhausted",
                request_id=context.request_id,
                trace_id=f"{context.run_id}:plan:{plan.revision}:budget_exhausted",
                parent_trace_id=plan_trace_id,
                name="plan_executor",
                kind="plan",
                metadata={
                    "run_id": context.run_id,
                    "old_revision": plan.parent_revision,
                    "new_revision": plan.revision,
                    "remaining_step_budget": self.max_total_steps - state.total_executed_steps,
                    "pending_step_ids": list(pending.keys()),
                    "decision_reason": "当前 revision 的 plan.max_steps 已耗尽",
                },
            )

        return _RevisionOutcome(
            trigger=trigger,
            executed_count=revision_executed,
            terminal=terminal,
        )

    def _execute_batch(
        self,
        steps: list[PlanStep],
        task: AgentTask,
        context: AgentContext,
        completed_results: dict[str, dict],
        plan_revision: int,
        parent_trace_id: str,
    ) -> dict[str, AgentResult]:
        if len(steps) == 1:
            step = steps[0]
            return {
                step.step_id: self._execute_step(
                    step=step,
                    task=task,
                    context=context,
                    completed_results=completed_results,
                    plan_revision=plan_revision,
                    parent_trace_id=parent_trace_id,
                )
            }

        results: dict[str, AgentResult] = {}
        base_memory = copy.deepcopy(context.memory)

        with ThreadPoolExecutor(max_workers=len(steps)) as executor:
            futures = {}
            for step in steps:
                step_context = AgentContext(
                    user_profile=context.user_profile,
                    memory=copy.deepcopy(base_memory),
                    context_packet=copy.deepcopy(context.context_packet),
                    current_trace_id=context.current_trace_id,
                    request_id=context.request_id,
                    run_id=context.run_id,
                )
                future = executor.submit(
                    self._execute_step,
                    step,
                    task,
                    step_context,
                    completed_results,
                    plan_revision,
                    parent_trace_id,
                )
                futures[future] = (step, step_context)

            step_contexts: dict[str, AgentContext] = {}
            for future in as_completed(futures):
                step, step_context = futures[future]
                results[step.step_id] = future.result()
                step_contexts[step.step_id] = step_context

        patches = []
        for step in steps:
            step_context = step_contexts[step.step_id]
            patches.append(
                (
                    step.step_id,
                    self.patch_builder.build(
                        before=base_memory,
                        after=step_context.memory,
                    ),
                )
            )

        self._ensure_no_patch_conflicts(patches)
        for _, patch in patches:
            self.patch_applier.apply(
                memory=context.memory,
                patch=patch,
            )

        return results

    def _execute_step(
        self,
        step: PlanStep,
        task: AgentTask,
        context: AgentContext,
        completed_results: dict[str, dict],
        plan_revision: int,
        parent_trace_id: str,
    ) -> AgentResult:
        sub_agent = self.registry.get(step.agent_name)
        bundle = self.context_builder.build(
            agent_name=step.agent_name,
            task=task,
            full_memory=context.memory,
            completed_results=completed_results,
            user_profile=context.user_profile,
        )
        context.context_packet = bundle.payload
        audit = bundle.audit.model_dump()

        self.event_emitter.emit(
            "context_built",
            request_id=context.request_id,
            parent_trace_id=context.current_trace_id,
            name=step.agent_name,
            kind="context",
            metadata={
                "selected_item_ids": audit["selected_item_ids"],
                "dropped_item_ids": [
                    item["item_id"] for item in audit["dropped_items"]
                ],
                "estimated_tokens": audit["estimated_tokens"],
                "token_budget": audit["token_budget"],
            },
        )

        return self.runner.run(
            task=task.content,
            agent=sub_agent,
            context=context,
            parent_trace_id=parent_trace_id,
            metadata={
                "called_by": "supervisor_agent",
                "step_id": step.step_id,
                "depends_on": step.depends_on,
                "input_source": step.input_source,
                "operation_id": f"{context.run_id}:step:{step.step_id}",
                "context_audit": audit,
                "plan_revision": plan_revision,
            },
        )

    def _build_snapshot(
        self,
        task: AgentTask,
        context: AgentContext,
        state: _ExecutionState,
        trigger: ReplanTrigger,
    ) -> ExecutionSnapshot:
        revision_prefix = f"{state.active_plan.revision}:"
        current_failed_steps = {
            key.split(":", 1)[1]: value
            for key, value in state.failed_attempts.items()
            if key.startswith(revision_prefix)
        }
        pending_step_ids = [
            step.step_id
            for step in state.active_plan.steps
            if step.step_id not in state.completed_steps
            and step.step_id not in state.skipped_steps
            and step.step_id not in current_failed_steps
        ]

        return ExecutionSnapshot(
            run_id=context.run_id,
            plan_revision=state.active_plan.revision,
            original_task=task.content,
            completed_steps=state.completed_steps,
            failed_steps=current_failed_steps,
            skipped_steps=list(state.skipped_steps),
            pending_step_ids=pending_step_ids,
            trigger=trigger,
            total_executed_steps=state.total_executed_steps,
            remaining_step_budget=max(0, self.max_total_steps - state.total_executed_steps),
        )

    def _pause_for_replan_approval(
        self,
        task: AgentTask,
        context: AgentContext,
        state: _ExecutionState,
        trigger: ReplanTrigger,
        decision: ReplanDecision,
        snapshot: ExecutionSnapshot,
        old_revision: int,
    ) -> dict:
        approval_id = str(uuid.uuid4())
        pending_approval = {
            "approval_id": approval_id,
            "approval_type": "replan",
            "run_id": context.run_id,
            "user_id": context.user_profile.user_id,
            "proposed_plan": decision.revised_plan.model_dump(),
            "trigger": trigger.model_dump(),
            "decision_reason": decision.reason,
            "old_revision": old_revision,
            "proposed_revision": decision.revised_plan.revision,
            "preserved_step_ids": decision.preserved_step_ids,
            "replaced_step_ids": decision.replaced_step_ids,
            "remaining_step_budget": snapshot.remaining_step_budget,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "resolved_at": None,
            "decision": None,
        }
        workflow_state = self._workflow_state(task=task, state=state)
        workflow_state["pending_approval"] = pending_approval

        self.event_emitter.emit(
            "approval_requested",
            request_id=context.request_id,
            trace_id=f"{context.run_id}:approval:{approval_id}:requested",
            parent_trace_id=f"{context.run_id}:replan:{decision.revised_plan.revision}",
            name="approval",
            kind="approval",
            metadata={
                "run_id": context.run_id,
                "approval_id": approval_id,
                "old_revision": old_revision,
                "new_revision": decision.revised_plan.revision,
                "trigger_type": trigger.trigger_type,
                "failed_step_id": trigger.failed_step_id,
                "remaining_step_budget": snapshot.remaining_step_budget,
                "decision_reason": decision.reason,
            },
        )
        self.event_emitter.emit(
            "waiting_for_approval",
            request_id=context.request_id,
            trace_id=f"{context.run_id}:approval:{approval_id}:waiting",
            parent_trace_id=f"{context.run_id}:approval:{approval_id}:requested",
            name="interrupt",
            kind="interrupt",
            metadata={
                "run_id": context.run_id,
                "approval_id": approval_id,
                "old_revision": old_revision,
                "new_revision": decision.revised_plan.revision,
                "trigger_type": trigger.trigger_type,
                "failed_step_id": trigger.failed_step_id,
                "remaining_step_budget": snapshot.remaining_step_budget,
                "decision_reason": "等待用户确认 Replan 生成的新计划",
            },
        )
        self._save_checkpoint(
            run_id=context.run_id,
            request_id=context.request_id,
            current_step=None,
            workflow_state=workflow_state,
            status="waiting_approval",
        )

        return {
            "step_results": state.completed_steps,
            "messages": state.messages,
            "success": True,
            "status": "waiting_approval",
            "run_id": context.run_id,
            "approval_id": approval_id,
            "proposed_revision": decision.revised_plan.revision,
            "final_plan": state.active_plan.model_dump(),
            "proposed_plan": decision.revised_plan.model_dump(),
            "plan_revision": state.active_plan.revision,
            "replan_count": state.replan_count,
            "completed_steps": state.completed_steps,
            "failed_attempts": state.failed_attempts,
            "replan_history": state.replan_history,
            "pending_approval": pending_approval,
        }

    def _is_success(self, state: _ExecutionState) -> bool:
        if not state.active_plan.steps:
            return False

        return all(
            step.step_id in state.completed_steps
            for step in state.active_plan.steps
        )

    def _state_result(
        self,
        workflow_state: dict,
        status: str,
    ) -> dict:
        active_plan = workflow_state.get("active_plan", {})
        pending_approval = workflow_state.get("pending_approval")
        success = status not in {"failed", "rejected", "resume_failed"}

        return {
            "step_results": workflow_state.get("completed_steps", {}),
            "messages": workflow_state.get("messages", []),
            "success": success,
            "status": status,
            "run_id": pending_approval.get("run_id") if pending_approval else None,
            "approval_id": pending_approval.get("approval_id") if pending_approval else None,
            "proposed_revision": pending_approval.get("proposed_revision") if pending_approval else None,
            "final_plan": active_plan,
            "plan_revision": workflow_state.get("plan_revision"),
            "replan_count": workflow_state.get("replan_count", 0),
            "completed_steps": workflow_state.get("completed_steps", {}),
            "failed_attempts": workflow_state.get("failed_attempts", {}),
            "replan_history": workflow_state.get("replan_history", []),
            "pending_approval": pending_approval,
        }

    def _waiting_approval_result(self, checkpoint: dict) -> dict:
        workflow_state = checkpoint.get("workflow_state", {})
        result = self._state_result(
            workflow_state=workflow_state,
            status="waiting_approval",
        )
        pending_approval = workflow_state.get("pending_approval", {})
        result.update(
            {
                "run_id": checkpoint.get("run_id"),
                "approval_id": pending_approval.get("approval_id"),
                "proposed_revision": pending_approval.get("proposed_revision"),
                "proposed_plan": pending_approval.get("proposed_plan"),
            }
        )
        return result

    def _rejected_result(self, checkpoint: dict) -> dict:
        workflow_state = checkpoint.get("workflow_state", {})
        result = self._state_result(
            workflow_state=workflow_state,
            status="rejected",
        )
        result["run_id"] = checkpoint.get("run_id")
        return result

    def _load_state(
        self,
        initial_plan: SupervisorPlan,
        task: AgentTask,
        context: AgentContext,
    ) -> _ExecutionState:
        checkpoint = self._load_checkpoint(
            run_id=context.run_id,
            user_id=context.user_profile.user_id,
            task_fingerprint=self._task_fingerprint(
                task=task,
                user_id=context.user_profile.user_id,
            ),
        )
        if not checkpoint:
            return _ExecutionState(
                active_plan=initial_plan,
                plan_history=[initial_plan.model_dump()],
            )

        workflow_state = checkpoint.get("workflow_state", {})
        active_plan_data = workflow_state.get("active_plan") or initial_plan.model_dump()
        active_plan = SupervisorPlan.model_validate(active_plan_data)

        return _ExecutionState(
            active_plan=active_plan,
            completed_steps=workflow_state.get("completed_steps", {}),
            failed_attempts=workflow_state.get("failed_attempts", {}),
            skipped_steps=set(workflow_state.get("skipped_steps", [])),
            messages=workflow_state.get("messages", []),
            total_executed_steps=workflow_state.get("total_executed_steps", 0),
            replan_count=workflow_state.get("replan_count", 0),
            plan_history=workflow_state.get("plan_history", [active_plan.model_dump()]),
            replan_history=workflow_state.get("replan_history", []),
            pending_approval=workflow_state.get("pending_approval"),
        )

    def _workflow_state(
        self,
        task: AgentTask,
        state: _ExecutionState,
    ) -> dict:
        workflow_state = {
            "task": task.model_dump(),
            "active_plan": state.active_plan.model_dump(),
            "completed_steps": state.completed_steps,
            "failed_attempts": state.failed_attempts,
            "skipped_steps": list(state.skipped_steps),
            "messages": state.messages,
            "total_executed_steps": state.total_executed_steps,
            "replan_count": state.replan_count,
            "plan_history": state.plan_history,
            "replan_history": state.replan_history,
            "plan_revision": state.active_plan.revision,
            "workflow_schema_version": self.WORKFLOW_SCHEMA_VERSION,
            "user_id": task.metadata.get("user_id"),
            "task_fingerprint": task.metadata.get("task_fingerprint"),
        }
        if state.pending_approval is not None:
            workflow_state["pending_approval"] = state.pending_approval

        return workflow_state

    def _replan_history_item(
        self,
        trigger: ReplanTrigger,
        decision_reason: str,
        old_revision: int,
        new_revision: int | None,
    ) -> dict:
        return {
            "trigger": trigger.model_dump(),
            "decision_reason": decision_reason,
            "old_revision": old_revision,
            "new_revision": new_revision,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def _emit_replan_event(
        self,
        event_type: str,
        context: AgentContext,
        trigger: ReplanTrigger,
        old_revision: int,
        new_revision: int | None = None,
        remaining_step_budget: int | None = None,
        decision_reason: str | None = None,
    ) -> None:
        self.event_emitter.emit(
            event_type,
            request_id=context.request_id,
            trace_id=self._replan_event_trace_id(
                context=context,
                event_type=event_type,
                old_revision=old_revision,
                new_revision=new_revision,
            ),
            parent_trace_id=context.current_trace_id,
            name="replanner",
            kind="replan",
            metadata={
                "run_id": context.run_id,
                "old_revision": old_revision,
                "new_revision": new_revision,
                "trigger_type": trigger.trigger_type,
                "failed_step_id": trigger.failed_step_id,
                "remaining_step_budget": remaining_step_budget,
                "decision_reason": decision_reason,
            },
        )

    def _replan_event_trace_id(
        self,
        context: AgentContext,
        event_type: str,
        old_revision: int,
        new_revision: int | None,
    ) -> str:
        if event_type == "replan_started" and new_revision is not None:
            return f"{context.run_id}:replan:{new_revision}"

        if new_revision is not None:
            return f"{context.run_id}:replan:{new_revision}:{event_type}"

        return f"{context.run_id}:replan:{old_revision}:{event_type}:{uuid.uuid4()}"

    def _with_trace_parent(
        self,
        context: AgentContext,
        parent_trace_id: str,
    ) -> AgentContext:
        return AgentContext(
            user_profile=context.user_profile,
            memory=context.memory,
            context_packet=context.context_packet,
            current_trace_id=parent_trace_id,
            request_id=context.request_id,
            run_id=context.run_id,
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
        run_id: str | None,
        user_id: str | None = None,
        task_fingerprint: str | None = None,
    ) -> dict | None:
        if self.checkpoint_store is None or not run_id:
            return None

        checkpoint = self.checkpoint_store.load_checkpoint(run_id)
        if checkpoint is None:
            return None

        if checkpoint.get("workflow_schema_version") != self.WORKFLOW_SCHEMA_VERSION:
            raise CheckpointIdentityMismatch(
                f"checkpoint schema 不匹配：run_id={run_id}"
            )

        if checkpoint.get("user_id") != user_id:
            raise CheckpointIdentityMismatch(
                f"checkpoint user_id 不匹配：run_id={run_id}"
            )

        if checkpoint.get("task_fingerprint") != task_fingerprint:
            raise CheckpointIdentityMismatch(
                f"checkpoint task_fingerprint 不匹配：run_id={run_id}"
            )

        if checkpoint.get("status") not in {"running", "failed"}:
            return None

        return checkpoint

    def _load_checkpoint_any(
        self,
        run_id: str | None,
        user_id: str | None,
        task_fingerprint: str | None,
        allow_unknown_task: bool = False,
    ) -> dict | None:
        if self.checkpoint_store is None or not run_id:
            return None

        checkpoint = self.checkpoint_store.load_checkpoint(run_id)
        if checkpoint is None:
            return None

        if checkpoint.get("workflow_schema_version") != self.WORKFLOW_SCHEMA_VERSION:
            raise CheckpointIdentityMismatch(
                f"checkpoint schema 不匹配：run_id={run_id}"
            )

        if checkpoint.get("user_id") != user_id:
            raise CheckpointIdentityMismatch(
                f"checkpoint user_id 不匹配：run_id={run_id}"
            )

        if not allow_unknown_task and checkpoint.get("task_fingerprint") != task_fingerprint:
            raise CheckpointIdentityMismatch(
                f"checkpoint task_fingerprint 不匹配：run_id={run_id}"
            )

        return checkpoint

    def _save_checkpoint(
        self,
        run_id: str | None,
        request_id: str | None,
        current_step: str | None,
        workflow_state: dict,
        status: str,
    ) -> None:
        if self.checkpoint_store is None or not run_id or not request_id:
            return

        self.checkpoint_store.save_checkpoint(
            run_id=run_id,
            request_id=request_id,
            user_id=workflow_state.get("user_id"),
            task_fingerprint=workflow_state.get("task_fingerprint"),
            workflow_schema_version=workflow_state.get(
                "workflow_schema_version",
                self.WORKFLOW_SCHEMA_VERSION,
            ),
            current_step=current_step,
            workflow_state=workflow_state,
            status=status,
        )

    def _task_fingerprint(self, task: AgentTask, user_id: str) -> str:
        payload = {
            "user_id": user_id,
            "content": task.content,
            "intent_hint": task.intent_hint,
            "source": task.source,
            "constraints": task.constraints,
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _ensure_no_patch_conflicts(self, patches) -> None:
        touched: dict[str, str] = {}

        for step_id, patch in patches:
            keys = set(patch.set.keys()) | set(patch.append.keys()) | set(patch.delete)
            for key in keys:
                if key.startswith("_"):
                    continue

                previous_step = touched.get(key)
                if previous_step is not None:
                    raise PolicyViolationError(
                        f"并行 StatePatch 冲突：{previous_step} 与 {step_id} 同时修改 {key}"
                    )

                touched[key] = step_id
