from typing import Dict
from uuid import uuid4

from app.core.schemas import (
    UserProfile,
    AgentResult,
    AgentContext,
    AgentTask,
    ProgressReport,
    WeeklyReviewReport,
    DailyLog,
)
from app.core.ports import MemoryRepository
from app.harness.context_builder import ContextBuilder
from app.harness.registry import AgentRegistry
from app.harness.runner import AgentRunner
from app.harness.memory_manager import MemoryManager
from app.services.intent_classifier import IntentClassifier



class LifeCutService:
    def __init__(
        self,
        registry: AgentRegistry,
        agent_runner: AgentRunner,
        memory_store: MemoryRepository,
        context_builder: ContextBuilder | None = None,
        plan_executor=None,
        intent_classifier: IntentClassifier | None = None,
        intent_mode: str = "off",
        memory_manager: MemoryManager | None = None,
    ):
        if intent_mode not in {"off", "shadow", "assist"}:
            raise ValueError(
                "intent_mode 只能是 off、shadow 或 assist"
            )
        self.registry = registry
        self.agent_runner = agent_runner
        self.memory_store = memory_store
        self.context_builder = context_builder or ContextBuilder()
        self.plan_executor = plan_executor
        self.intent_classifier = intent_classifier
        self.intent_mode = intent_mode
        self.memory_manager = memory_manager

    def handle_task(
            self,
            task: AgentTask,
            user_profile: UserProfile,
            request_id: str | None = None,
            run_id: str | None = None,
    ) -> AgentResult:
        actual_run_id = run_id or task.run_id or str(uuid4())
        task.run_id = actual_run_id
        # 1. 加载用户历史记忆
        memory = self.memory_store.load_memory(user_profile.user_id)
        if self.memory_manager is not None:
            self.memory_manager.prepare(memory)

        intent_prediction = None
        if (
            self.intent_classifier is not None
            and self.intent_mode != "off"
        ):
            intent_prediction = self.intent_classifier.classify(task)
            task.metadata["intent_prediction"] = (
                intent_prediction.model_dump()
            )
            if (
                self.intent_mode == "assist"
                and task.intent_hint is None
                and intent_prediction.suggested_hint is not None
            ):
                task.intent_hint = intent_prediction.suggested_hint

        # 2. 构造运行上下文
        context = AgentContext(
            user_profile=user_profile,
            memory=memory,
            request_id=request_id or str(uuid4()),
            run_id=actual_run_id,
        )

        # 3. 将类型化任务写入共享上下文，供 Supervisor 规划使用
        context.memory["_current_agent_task"] = task.model_dump()
        supervisor_context = self.context_builder.build(
            agent_name="supervisor_agent",
            task=task,
            full_memory=context.memory,
            completed_results={},
            user_profile=user_profile,
        )
        context.context_packet = supervisor_context.payload

        # 4. 所有业务请求统一进入 Supervisor
        supervisor = self.registry.get("supervisor_agent")
        result = self.agent_runner.run(
            task=task.content,
            agent=supervisor,
            context=context,
            metadata={
                "agent_task": task.model_dump(),
                "run_id": actual_run_id,
                "operation_id": task.operation_id,
                "context_audit": supervisor_context.audit.model_dump(),
                "intent_prediction": (
                    intent_prediction.model_dump()
                    if intent_prediction is not None
                    else None
                ),
            }
        )

        # 5. 临时任务信息不作为长期用户记忆保存
        context.memory.pop("_current_agent_task", None)

        if self.memory_manager is not None:
            try:
                self.memory_manager.commit(
                    context.memory,
                    task=task,
                    result=result,
                    user_profile=user_profile,
                    request_id=context.request_id,
                    run_id=actual_run_id,
                )
                result.data["memory_v2"] = {
                    "updated": True,
                    "schema_version": 1,
                }
            except Exception as exc:
                # 增量记忆不能推翻已经完成的业务执行。
                result.data["memory_v2"] = {
                    "updated": False,
                    "error": str(exc),
                }

        # 6. 持久化更新后的记忆
        self.memory_store.save_memory(
            user_id=user_profile.user_id,
            memory=context.memory
        )
        return result

    def resolve_approval(
        self,
        run_id: str,
        approval_id: str,
        decision: str,
        user_profile: UserProfile,
        request_id: str | None = None,
    ) -> AgentResult:
        if self.plan_executor is None:
            raise RuntimeError("LifeCutService 缺少 PlanExecutor")

        memory = self.memory_store.load_memory(user_profile.user_id)
        if self.memory_manager is not None:
            self.memory_manager.prepare(memory)
        context = AgentContext(
            user_profile=user_profile,
            memory=memory,
            request_id=request_id or str(uuid4()),
            run_id=run_id,
        )
        execution = self.plan_executor.resolve_approval(
            run_id=run_id,
            approval_id=approval_id,
            decision=decision,
            context=context,
        )
        self.memory_store.save_memory(
            user_id=user_profile.user_id,
            memory=context.memory,
        )

        status = execution.get("status")
        message_by_status = {
            "completed": "审批通过，工作流执行完成",
            "running": "审批通过，工作流正在恢复",
            "resume_failed": "审批通过，但恢复执行失败，可重试",
            "rejected": "审批已拒绝",
            "waiting_approval": "工作流仍在等待审批",
            "failed": "审批处理完成，但工作流执行失败",
        }
        message = message_by_status.get(
            status,
            "审批状态已更新",
        )
        return AgentResult(
            agent_name="approval",
            success=execution.get("success", False),
            message=message,
            data={"execution": execution},
            request_id=context.request_id,
        )

    def handle(
            self,
            task: str,
            user_profile: UserProfile,
            request_id: str | None = None,
            run_id: str | None = None,
    ) -> AgentResult:
        agent_task = AgentTask(
            content=task,
            intent_hint=None,
            source="chat",
            run_id=run_id,
        )

        return self.handle_task(
            task=agent_task,
            user_profile=user_profile,
            request_id=request_id,
            run_id=run_id,
        )

    def create_checkin(
            self,
            text: str,
            user_profile: UserProfile,
            request_id: str | None = None,
            run_id: str | None = None,
    ) -> AgentResult:
        agent_task = AgentTask(
            content=text,
            intent_hint="checkin",
            source="api.checkins",
            run_id=run_id,
            metadata={
                "business_command": "create_checkin",
            }
        )

        return self.handle_task(
            task=agent_task,
            user_profile=user_profile,
            request_id=request_id,
            run_id=run_id,
        )

    def get_memory(self, user_id: str) -> Dict:
        """只读查询用户记忆，用于调试与测试"""
        return self.memory_store.load_memory(user_id)

    def get_progress_report(
        self,
        user_id: str,
    ) -> ProgressReport | None:
        memory = self.memory_store.load_memory(user_id)
        report_data = memory.get("last_progress_report")

        if report_data is None:
            return None

        return ProgressReport.model_validate(report_data)

    def get_weekly_review(
        self,
        user_id: str,
    ) -> WeeklyReviewReport | None:
        memory = self.memory_store.load_memory(user_id)
        report_data = memory.get("last_weekly_review")

        if report_data is None:
            return None

        return WeeklyReviewReport.model_validate(report_data)

    def get_daily_logs(
        self,
        user_id: str,
    ) -> list[DailyLog]:
        memory = self.memory_store.load_memory(user_id)

        return [
            DailyLog.model_validate(item)
            for item in memory.get("daily_logs", [])
        ]
