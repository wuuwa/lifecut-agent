import json

import pytest

from app.core.errors import CheckpointIdentityMismatch, PolicyViolationError
from app.core.schemas import (
    AgentContext,
    AgentResult,
    AgentTask,
    ExecutionSnapshot,
    PlanStep,
    ReplanTrigger,
    SupervisorPlan,
    UserProfile,
)
from app.harness.context_builder import ContextBuilder
from app.harness.guardrails import PlanGuardrail
from app.harness.llm_runner import LLMRunner
from app.harness.plan_executor import PlanExecutor
from app.harness.registry import AgentRegistry
from app.harness.replanner import Replanner
from app.harness.runner import AgentRunner
from app.harness.sqlite_checkpoint_store import SQLiteCheckpointStore
from app.harness.trace_view import TraceTreeRenderer
from app.core.runtime import EventEmitter
from app.api import create_app
from app.agents.base import BaseAgent
from app.services.lifecut_service import LifeCutService
from app.services.profile_service import ProfileService
from fastapi.testclient import TestClient


class CountingAgent:
    description = "test agent"

    def __init__(self, name, success=True, memory_key=None):
        self.name = name
        self.success = success
        self.calls = 0
        self.memory_key = memory_key

    def run(self, task, context):
        self.calls += 1
        if self.memory_key:
            context.memory[self.memory_key] = self.calls

        return AgentResult(
            agent_name=self.name,
            success=self.success,
            message=f"{self.name} ok 咨询专业人士" if self.success else f"{self.name} failed",
            error=None if self.success else "failed",
            request_id=context.request_id,
        )


class StaticLLM:
    model = "static-llm"

    def __init__(self, payload):
        self.payload = payload

    def generate(self, system_prompt, user_prompt):
        return json.dumps(self.payload, ensure_ascii=False)


class FlakyAgent:
    description = "flaky test agent"

    def __init__(self, name):
        self.name = name
        self.calls = 0

    def run(self, task, context):
        self.calls += 1
        success = self.calls > 1
        return AgentResult(
            agent_name=self.name,
            success=success,
            message="flaky ok 咨询专业人士" if success else "flaky failed",
            error=None if success else "failed",
            request_id=context.request_id,
        )


class ExplodingOnceAgent:
    description = "explode once"

    def __init__(self, name):
        self.name = name
        self.calls = 0

    def run(self, task, context):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("resume boom")
        return AgentResult(
            agent_name=self.name,
            success=True,
            message="recovered 咨询专业人士",
            request_id=context.request_id,
        )


class FixedPlanSupervisor(BaseAgent):
    name = "supervisor_agent"
    description = "fixed supervisor for API HITL tests"

    def __init__(self, plan_executor):
        self.plan_executor = plan_executor

    def run(self, task, context):
        agent_task = AgentTask.model_validate(context.memory["_current_agent_task"])
        plan = SupervisorPlan(
            selected_agents=["progress_agent"],
            steps=[
                PlanStep(
                    step_id="v1_progress_agent",
                    agent_name="progress_agent",
                    on_failure="replan",
                )
            ],
            dependencies={},
            reason="fixed v1",
            revision=1,
        )
        execution = self.plan_executor.execute(plan, agent_task, context)
        return AgentResult(
            agent_name=self.name,
            success=execution["success"],
            message="\n\n".join(execution["messages"]),
            data={"execution": execution},
            request_id=context.request_id,
        )


class InMemoryStore:
    def __init__(self):
        self.data = {}

    def load_memory(self, user_id):
        return dict(self.data.get(user_id, {}))

    def save_memory(self, user_id, memory):
        self.data[user_id] = dict(memory)

    def delete_memory(self, user_id):
        self.data.pop(user_id, None)


class InMemoryProfileRepo:
    def __init__(self):
        self.data = {}

    def save_profile(self, profile):
        self.data[profile.user_id] = profile

    def load_profile(self, user_id):
        return self.data.get(user_id)


def register_agents(*agents):
    registry = AgentRegistry()
    for agent in agents:
        registry.register(agent)
    return registry


def make_context(run_id="run-test", request_id="req-test", task_text="task"):
    context = AgentContext(
        user_profile=UserProfile(user_id="u1"),
        memory={},
        request_id=request_id,
        run_id=run_id,
    )
    context.memory["_current_agent_task"] = AgentTask(
        content=task_text,
        run_id=run_id,
    ).model_dump()
    return context


def make_replanner(registry, event_emitter, payload):
    return Replanner(
        llm_client=StaticLLM(payload),
        llm_runner=LLMRunner(event_emitter=event_emitter),
        context_builder=ContextBuilder(),
        plan_guardrail=PlanGuardrail(),
        registry=registry,
        event_emitter=event_emitter,
    )


def test_replan_v2_success_and_old_failure_does_not_poison_final_success():
    ok = CountingAgent("nutrition_agent", success=True)
    failing = CountingAgent("progress_agent", success=False)
    replacement = CountingAgent("checkin_agent", success=True)
    registry = register_agents(ok, failing, replacement)
    events = EventEmitter()
    payload = {
        "should_replan": True,
        "reason": "replace failed progress",
        "revised_plan": {
            "selected_agents": ["nutrition_agent", "checkin_agent"],
            "steps": [
                {
                    "step_id": "step_keep_nutrition",
                    "agent_name": "nutrition_agent",
                    "input_source": "task.content",
                    "depends_on": [],
                    "on_failure": "continue",
                },
                {
                    "step_id": "r2_checkin",
                    "agent_name": "checkin_agent",
                    "input_source": "task.content",
                    "depends_on": ["step_keep_nutrition"],
                    "on_failure": "abort",
                },
            ],
            "dependencies": {"r2_checkin": ["step_keep_nutrition"]},
            "reason": "v2",
            "max_steps": 2,
            "revision": 2,
            "parent_revision": 1,
        },
        "preserved_step_ids": ["step_keep_nutrition"],
        "replaced_step_ids": ["step_fail_progress"],
    }
    executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(event_emitter=events),
        event_emitter=events,
        context_builder=ContextBuilder(),
        replanner=make_replanner(registry, events, payload),
    )
    plan = SupervisorPlan(
        selected_agents=["nutrition_agent", "progress_agent"],
        steps=[
            PlanStep(step_id="step_keep_nutrition", agent_name="nutrition_agent"),
            PlanStep(step_id="step_fail_progress", agent_name="progress_agent", on_failure="replan"),
        ],
        dependencies={},
        reason="v1",
        max_steps=2,
        revision=1,
    )

    result = executor.execute(
        plan,
        AgentTask(content="最近减脂效果不好", run_id="run-replan"),
        make_context(run_id="run-replan", task_text="最近减脂效果不好"),
    )

    assert result["success"] is True
    assert result["plan_revision"] == 2
    assert result["replan_count"] == 1
    assert ok.calls == 1
    assert "1:step_fail_progress" in result["failed_attempts"]
    assert set(result["completed_steps"]) == {"step_keep_nutrition", "r2_checkin"}


def test_replanner_rejects_invalid_revision_and_cycle():
    registry = register_agents(CountingAgent("progress_agent"))
    context = make_context()
    current_plan = SupervisorPlan(
        selected_agents=["progress_agent"],
        steps=[PlanStep(step_id="s1", agent_name="progress_agent")],
        dependencies={},
        reason="v1",
        revision=1,
    )
    snapshot = ExecutionSnapshot(
        run_id="run-test",
        plan_revision=1,
        original_task="task",
        completed_steps={},
        failed_steps={"s1": {"success": False}},
        skipped_steps=[],
        pending_step_ids=[],
        trigger=ReplanTrigger(
            trigger_type="step_failed",
            failed_step_id="s1",
            reason="failed",
            retryable=True,
        ),
        total_executed_steps=1,
        remaining_step_budget=5,
    )
    invalid_revision = {
        "should_replan": True,
        "reason": "bad revision",
        "revised_plan": {
            "selected_agents": ["progress_agent"],
            "steps": [{"step_id": "r2", "agent_name": "progress_agent"}],
            "dependencies": {},
            "reason": "bad",
            "max_steps": 1,
            "revision": 3,
            "parent_revision": 1,
        },
        "preserved_step_ids": [],
        "replaced_step_ids": ["s1"],
    }
    decision = make_replanner(registry, EventEmitter(), invalid_revision).replan(
        current_plan,
        AgentTask(content="task"),
        context,
        snapshot,
    )
    assert decision.should_replan is False
    assert "版本错误" in decision.reason

    cyclic = {
        "should_replan": True,
        "reason": "cycle",
        "revised_plan": {
            "selected_agents": ["progress_agent"],
            "steps": [
                {"step_id": "a", "agent_name": "progress_agent", "depends_on": ["b"]},
                {"step_id": "b", "agent_name": "progress_agent", "depends_on": ["a"]},
            ],
            "dependencies": {"a": ["b"], "b": ["a"]},
            "reason": "cycle",
            "max_steps": 2,
            "revision": 2,
            "parent_revision": 1,
        },
        "preserved_step_ids": [],
        "replaced_step_ids": ["s1"],
    }
    decision = make_replanner(registry, EventEmitter(), cyclic).replan(
        current_plan,
        AgentTask(content="task"),
        context,
        snapshot,
    )
    assert decision.should_replan is False
    assert "循环依赖" in decision.reason


def test_replan_budget_exhausted_event_when_max_replans_zero():
    failing = CountingAgent("progress_agent", success=False)
    registry = register_agents(failing)
    events = EventEmitter()
    executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(event_emitter=events),
        event_emitter=events,
        context_builder=ContextBuilder(),
        replanner=object(),
        max_replans=0,
    )
    plan = SupervisorPlan(
        selected_agents=["progress_agent"],
        steps=[PlanStep(step_id="p1", agent_name="progress_agent", on_failure="replan")],
        dependencies={},
        reason="v1",
        revision=1,
    )

    result = executor.execute(
        plan,
        AgentTask(content="task", run_id="budget-run"),
        make_context(run_id="budget-run", request_id="budget-req"),
    )

    assert result["success"] is False
    assert "1:p1" in result["failed_attempts"]
    assert "replan_budget_exhausted" in [
        event.event_type for event in events.get_events("budget-req")
    ]


def test_checkpoint_validates_task_fingerprint_and_resume(tmp_path):
    first = CountingAgent("nutrition_agent", success=True)
    second = CountingAgent("workout_agent", success=True)
    registry = register_agents(first, second)
    checkpoint_store = SQLiteCheckpointStore(str(tmp_path / "checkpoints.db"))
    executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(),
        checkpoint_store=checkpoint_store,
        max_total_steps=1,
    )
    plan = SupervisorPlan(
        selected_agents=["nutrition_agent", "workout_agent"],
        steps=[
            PlanStep(step_id="s1", agent_name="nutrition_agent"),
            PlanStep(step_id="s2", agent_name="workout_agent", depends_on=["s1"]),
        ],
        dependencies={"s2": ["s1"]},
        reason="v1",
        revision=1,
        max_steps=2,
    )
    task = AgentTask(content="task-a", run_id="resume-run")
    context = make_context(run_id="resume-run", task_text="task-a")

    first_result = executor.execute(plan, task, context)
    assert first_result["success"] is False
    assert first.calls == 1
    assert second.calls == 0

    second_executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(),
        checkpoint_store=checkpoint_store,
        max_total_steps=2,
    )
    second_result = second_executor.execute(
        plan,
        AgentTask(content="task-a", run_id="resume-run"),
        make_context(run_id="resume-run", task_text="task-a"),
    )
    assert second_result["success"] is True
    assert first.calls == 1
    assert second.calls == 1

    third_executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(),
        checkpoint_store=checkpoint_store,
        max_total_steps=2,
    )
    with pytest.raises(CheckpointIdentityMismatch):
        third_executor.execute(
            plan,
            AgentTask(content="different-task", run_id="resume-run"),
            make_context(run_id="resume-run", task_text="different-task"),
        )
    assert first.calls == 1


def test_checkpoint_with_null_identity_is_not_resumable(tmp_path):
    agent = CountingAgent("nutrition_agent", success=True)
    registry = register_agents(agent)
    checkpoint_store = SQLiteCheckpointStore(str(tmp_path / "legacy.db"))
    checkpoint_store.save_checkpoint(
        run_id="legacy-run",
        request_id="legacy-req",
        user_id=None,
        task_fingerprint=None,
        workflow_schema_version=1,
        current_step=None,
        workflow_state={
            "active_plan": SupervisorPlan(
                selected_agents=["nutrition_agent"],
                steps=[PlanStep(step_id="s1", agent_name="nutrition_agent")],
                dependencies={},
                reason="legacy",
                revision=1,
            ).model_dump(),
            "completed_steps": {},
        },
        status="running",
    )
    executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(),
        checkpoint_store=checkpoint_store,
    )

    with pytest.raises(CheckpointIdentityMismatch):
        executor.execute(
            SupervisorPlan(
                selected_agents=["nutrition_agent"],
                steps=[PlanStep(step_id="s1", agent_name="nutrition_agent")],
                dependencies={},
                reason="v1",
                revision=1,
            ),
            AgentTask(content="task", run_id="legacy-run"),
            make_context(run_id="legacy-run", task_text="task"),
        )


def test_parallel_abort_registers_all_batch_results_and_side_effects():
    failing = CountingAgent("progress_agent", success=False)
    ok = CountingAgent("nutrition_agent", success=True, memory_key="nutrition_side_effect")
    registry = register_agents(failing, ok)
    executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(),
        context_builder=ContextBuilder(),
    )
    plan = SupervisorPlan(
        selected_agents=["progress_agent", "nutrition_agent"],
        steps=[
            PlanStep(step_id="fail", agent_name="progress_agent", on_failure="abort"),
            PlanStep(step_id="ok", agent_name="nutrition_agent"),
        ],
        dependencies={},
        reason="parallel",
        revision=1,
    )
    context = make_context(run_id="parallel-run")

    result = executor.execute(
        plan,
        AgentTask(content="task", run_id="parallel-run"),
        context,
    )

    assert result["success"] is False
    assert "ok" in result["completed_steps"]
    assert "1:fail" in result["failed_attempts"]
    assert context.memory["nutrition_side_effect"] == 1


def test_trace_tree_renders_replan_runtime_events():
    events = EventEmitter()
    trigger = ReplanTrigger(
        trigger_type="step_failed",
        failed_step_id="p1",
        reason="failed",
        retryable=True,
    )
    events.emit(
        "replan_triggered",
        request_id="trace-req",
        parent_trace_id=None,
        name="replanner",
        kind="replan",
        metadata={
            "old_revision": 1,
            "new_revision": 2,
            "trigger_type": trigger.trigger_type,
        },
    )

    output = TraceTreeRenderer().render(
        agent_traces=[],
        tool_traces=[],
        llm_traces=[],
        runtime_events=events.get_events("trace-req"),
    )

    assert "[replan] replan_triggered step_failed revision=1->2" in output


def hitl_payload():
    return {
        "should_replan": True,
        "reason": "补充打卡后重跑进度",
        "revised_plan": {
            "selected_agents": ["checkin_agent", "progress_agent"],
            "steps": [
                {
                    "step_id": "r2_checkin_agent",
                    "agent_name": "checkin_agent",
                    "input_source": "task.content",
                    "depends_on": [],
                    "on_failure": "abort",
                },
                {
                    "step_id": "r2_progress_agent",
                    "agent_name": "progress_agent",
                    "input_source": "task.content",
                    "depends_on": ["r2_checkin_agent"],
                    "on_failure": "abort",
                },
            ],
            "dependencies": {
                "r2_progress_agent": ["r2_checkin_agent"],
            },
            "reason": "Plan v2",
            "max_steps": 2,
            "revision": 2,
            "parent_revision": 1,
        },
        "preserved_step_ids": [],
        "replaced_step_ids": ["v1_progress_agent"],
    }


def build_hitl_executor(tmp_path):
    progress = FlakyAgent("progress_agent")
    checkin = CountingAgent("checkin_agent", success=True)
    registry = register_agents(progress, checkin)
    events = EventEmitter()
    checkpoint_store = SQLiteCheckpointStore(str(tmp_path / "hitl.db"))
    executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(event_emitter=events),
        checkpoint_store=checkpoint_store,
        event_emitter=events,
        context_builder=ContextBuilder(),
        replanner=make_replanner(registry, events, hitl_payload()),
        require_replan_approval=True,
    )
    plan = SupervisorPlan(
        selected_agents=["progress_agent"],
        steps=[
            PlanStep(
                step_id="v1_progress_agent",
                agent_name="progress_agent",
                on_failure="replan",
            )
        ],
        dependencies={},
        reason="Plan v1",
        revision=1,
    )
    task = AgentTask(
        content="最近减脂效果不好，分析原因并调整下周方案",
        run_id="hitl-run",
    )
    return executor, plan, task, progress, checkin, events, checkpoint_store


def test_hitl_replan_waits_for_approval_before_plan_v2(tmp_path):
    executor, plan, task, progress, checkin, events, checkpoint_store = build_hitl_executor(tmp_path)
    context = make_context(
        run_id="hitl-run",
        request_id="hitl-req",
        task_text=task.content,
    )

    result = executor.execute(plan, task, context)

    assert result["success"] is True
    assert result["status"] == "waiting_approval"
    assert result["proposed_revision"] == 2
    assert progress.calls == 1
    assert checkin.calls == 0
    checkpoint = checkpoint_store.load_checkpoint("hitl-run")
    assert checkpoint["status"] == "waiting_approval"
    assert checkpoint["workflow_state"]["active_plan"]["revision"] == 1
    assert checkpoint["workflow_state"]["pending_approval"]["proposed_plan"]["revision"] == 2
    assert "approval_requested" in [
        event.event_type for event in events.get_events("hitl-req")
    ]


def test_hitl_approve_resumes_from_checkpoint_and_is_idempotent(tmp_path):
    executor, plan, task, progress, checkin, events, checkpoint_store = build_hitl_executor(tmp_path)
    context = make_context(
        run_id="hitl-run",
        request_id="hitl-req",
        task_text=task.content,
    )
    waiting = executor.execute(plan, task, context)
    approval_id = waiting["approval_id"]

    approved = executor.resolve_approval(
        run_id="hitl-run",
        approval_id=approval_id,
        decision="approve",
        context=make_context(
            run_id="hitl-run",
            request_id="approve-req",
            task_text=task.content,
        ),
    )

    assert approved["success"] is True
    assert approved["status"] == "completed"
    assert approved["plan_revision"] == 2
    assert set(approved["completed_steps"]) == {"r2_checkin_agent", "r2_progress_agent"}
    assert progress.calls == 2
    assert checkin.calls == 1

    repeated = executor.resolve_approval(
        run_id="hitl-run",
        approval_id=approval_id,
        decision="approve",
        context=make_context(
            run_id="hitl-run",
            request_id="approve-again-req",
            task_text=task.content,
        ),
    )
    assert repeated["success"] is True
    assert progress.calls == 2
    assert checkin.calls == 1


def test_hitl_reject_stops_workflow_and_blocks_later_approve(tmp_path):
    executor, plan, task, progress, checkin, events, checkpoint_store = build_hitl_executor(tmp_path)
    waiting = executor.execute(
        plan,
        task,
        make_context(run_id="hitl-run", request_id="reject-req", task_text=task.content),
    )

    rejected = executor.resolve_approval(
        run_id="hitl-run",
        approval_id=waiting["approval_id"],
        decision="reject",
        context=make_context(run_id="hitl-run", request_id="reject-approval-req", task_text=task.content),
    )
    assert rejected["status"] == "rejected"
    assert checkin.calls == 0

    with pytest.raises(PolicyViolationError):
        executor.resolve_approval(
            run_id="hitl-run",
            approval_id=waiting["approval_id"],
            decision="approve",
            context=make_context(run_id="hitl-run", request_id="late-approve-req", task_text=task.content),
        )


def test_hitl_approval_is_bound_to_user(tmp_path):
    executor, plan, task, progress, checkin, events, checkpoint_store = build_hitl_executor(tmp_path)
    waiting = executor.execute(
        plan,
        task,
        make_context(run_id="hitl-run", request_id="user-bind-req", task_text=task.content),
    )
    other_user_context = AgentContext(
        user_profile=UserProfile(user_id="other_user"),
        memory={},
        request_id="other-approve-req",
        run_id="hitl-run",
    )

    with pytest.raises(CheckpointIdentityMismatch):
        executor.resolve_approval(
            run_id="hitl-run",
            approval_id=waiting["approval_id"],
            decision="approve",
            context=other_user_context,
        )


def test_hitl_resume_failed_can_be_retried_by_repeated_approve(tmp_path):
    progress = FlakyAgent("progress_agent")
    checkin = CountingAgent("checkin_agent", success=True)
    registry = register_agents(progress, checkin)
    events = EventEmitter()
    checkpoint_store = SQLiteCheckpointStore(str(tmp_path / "resume_failed.db"))
    executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(event_emitter=events),
        checkpoint_store=checkpoint_store,
        event_emitter=events,
        context_builder=ContextBuilder(),
        replanner=make_replanner(registry, events, hitl_payload()),
        require_replan_approval=True,
    )
    plan = SupervisorPlan(
        selected_agents=["progress_agent"],
        steps=[
            PlanStep(
                step_id="v1_progress_agent",
                agent_name="progress_agent",
                on_failure="replan",
            )
        ],
        dependencies={},
        reason="v1",
        revision=1,
    )
    task = AgentTask(content="task", run_id="resume-failed-run")
    waiting = executor.execute(
        plan,
        task,
        make_context(run_id="resume-failed-run", request_id="rf-req", task_text="task"),
    )
    original_execute = executor.execute
    should_fail = {"value": True}

    def fail_resume_once(*args, **kwargs):
        if should_fail["value"]:
            should_fail["value"] = False
            raise RuntimeError("resume boom")
        return original_execute(*args, **kwargs)

    executor.execute = fail_resume_once

    first = executor.resolve_approval(
        run_id="resume-failed-run",
        approval_id=waiting["approval_id"],
        decision="approve",
        context=make_context(run_id="resume-failed-run", request_id="rf-approve-1", task_text="task"),
    )
    assert first["status"] == "resume_failed"
    assert checkin.calls == 0

    second = executor.resolve_approval(
        run_id="resume-failed-run",
        approval_id=waiting["approval_id"],
        decision="approve",
        context=make_context(run_id="resume-failed-run", request_id="rf-approve-2", task_text="task"),
    )
    assert second["status"] == "completed"
    assert checkin.calls == 1


def test_concurrent_duplicate_approve_returns_running_without_execute(tmp_path):
    executor, plan, task, progress, checkin, events, checkpoint_store = build_hitl_executor(tmp_path)
    waiting = executor.execute(
        plan,
        task,
        make_context(run_id="hitl-run", request_id="dup-approve-req", task_text=task.content),
    )
    checkpoint = checkpoint_store.load_checkpoint("hitl-run")
    workflow_state = checkpoint["workflow_state"]
    pending_approval = workflow_state["pending_approval"]
    pending_approval["decision"] = "running"
    workflow_state["pending_approval"] = pending_approval
    workflow_state["active_plan"] = pending_approval["proposed_plan"]
    workflow_state["plan_revision"] = pending_approval["proposed_revision"]
    assert checkpoint_store.compare_and_update_checkpoint(
        run_id="hitl-run",
        expected_version=checkpoint["version"],
        expected_status="waiting_approval",
        request_id="other-approve",
        workflow_state=workflow_state,
        status="running",
    )

    original_execute = executor.execute

    def fail_if_called(*args, **kwargs):
        raise AssertionError("duplicate approve must not execute workflow")

    executor.execute = fail_if_called
    result = executor.resolve_approval(
        run_id="hitl-run",
        approval_id=waiting["approval_id"],
        decision="approve",
        context=make_context(run_id="hitl-run", request_id="dup-approve-2", task_text=task.content),
    )
    executor.execute = original_execute

    assert result["status"] == "running"
    assert checkin.calls == 0


def test_checkpoint_compare_and_update_prevents_stale_approval_write(tmp_path):
    checkpoint_store = SQLiteCheckpointStore(str(tmp_path / "cas.db"))
    plan = SupervisorPlan(
        selected_agents=["progress_agent"],
        steps=[PlanStep(step_id="s1", agent_name="progress_agent")],
        dependencies={},
        reason="v1",
    )
    workflow_state = {
        "active_plan": plan.model_dump(),
        "pending_approval": {"approval_id": "a1", "decision": None},
    }
    checkpoint_store.save_checkpoint(
        run_id="cas-run",
        request_id="cas-req",
        user_id="u1",
        task_fingerprint="fp",
        workflow_schema_version=1,
        current_step=None,
        workflow_state=workflow_state,
        status="waiting_approval",
    )
    checkpoint = checkpoint_store.load_checkpoint("cas-run")
    assert checkpoint_store.compare_and_update_checkpoint(
        run_id="cas-run",
        expected_version=checkpoint["version"],
        expected_status="waiting_approval",
        request_id="cas-approve",
        workflow_state={**workflow_state, "pending_approval": {"approval_id": "a1", "decision": "approved_pending_resume"}},
        status="approved_pending_resume",
    )
    assert not checkpoint_store.compare_and_update_checkpoint(
        run_id="cas-run",
        expected_version=checkpoint["version"],
        expected_status="waiting_approval",
        request_id="cas-reject",
        workflow_state={**workflow_state, "pending_approval": {"approval_id": "a1", "decision": "rejected"}},
        status="rejected",
    )


def test_http_user_scoped_hitl_approval_round_trip_is_idempotent(tmp_path):
    progress = FlakyAgent("progress_agent")
    checkin = CountingAgent("checkin_agent", success=True)
    registry = register_agents(progress, checkin)
    events = EventEmitter()
    checkpoint_store = SQLiteCheckpointStore(str(tmp_path / "http_hitl.db"))
    executor = PlanExecutor(
        registry=registry,
        runner=AgentRunner(event_emitter=events),
        checkpoint_store=checkpoint_store,
        event_emitter=events,
        context_builder=ContextBuilder(),
        replanner=make_replanner(registry, events, hitl_payload()),
        require_replan_approval=True,
    )
    registry.register(FixedPlanSupervisor(executor))
    service = LifeCutService(
        registry=registry,
        agent_runner=AgentRunner(event_emitter=events),
        memory_store=InMemoryStore(),
        context_builder=ContextBuilder(),
        plan_executor=executor,
    )
    profile_repo = InMemoryProfileRepo()
    profile_service = ProfileService(profile_repo)
    profile = UserProfile(user_id="HTTP_HITL_USER")
    profile_service.save(profile)
    client = TestClient(create_app(service, profile_service=profile_service))

    response = client.post(
        "/v1/users/HTTP_HITL_USER/chat",
        json={
            "task": "最近减脂效果不好，分析原因并调整下周方案",
            "run_id": "http-hitl-run",
        },
    )
    assert response.status_code == 200
    body = response.json()
    execution = body["data"]["execution"]
    assert body["success"] is True
    assert execution["status"] == "waiting_approval"
    assert checkin.calls == 0
    approval_id = execution["approval_id"]

    approve = client.post(
        f"/v1/users/HTTP_HITL_USER/runs/http-hitl-run/approvals/{approval_id}",
        json={"decision": "approve"},
    )
    assert approve.status_code == 200
    approved_execution = approve.json()["data"]["execution"]
    assert approved_execution["status"] == "completed"
    assert checkin.calls == 1
    assert progress.calls == 2

    approve_again = client.post(
        f"/v1/users/HTTP_HITL_USER/runs/http-hitl-run/approvals/{approval_id}",
        json={"decision": "approve"},
    )
    assert approve_again.status_code == 200
    assert approve_again.json()["data"]["execution"]["status"] == "completed"
    assert checkin.calls == 1
    assert progress.calls == 2
