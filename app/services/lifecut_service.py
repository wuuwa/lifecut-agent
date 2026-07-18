from typing import Dict
from uuid import uuid4

from app.core.schemas import UserProfile, AgentResult, AgentContext, ProgressReport, WeeklyReviewReport, DailyLog
from app.core.ports import MemoryRepository
from app.harness.registry import AgentRegistry
from app.harness.runner import AgentRunner



class LifeCutService:
    def __init__(
        self,
        registry: AgentRegistry,
        agent_runner: AgentRunner,
        memory_store: MemoryRepository
    ):
        self.registry = registry
        self.agent_runner = agent_runner
        self.memory_store = memory_store

    def handle(
            self,
            task: str,
            user_profile: UserProfile,
            request_id: str | None = None
    ) -> AgentResult:
        # 1. 加载用户历史记忆
        memory = self.memory_store.load_memory(user_profile.user_id)
        # 2. 构造运行上下文
        context = AgentContext(
            user_profile=user_profile,
            memory=memory,
            request_id=request_id or str(uuid4())
        )
        # 3. 获取顶层总管Agent
        supervisor = self.registry.get("supervisor_agent")
        # 4. 执行任务调度
        result = self.agent_runner.run(
            task=task,
            agent=supervisor,
            context=context
        )
        # 5. 持久化更新后的记忆
        self.memory_store.save_memory(
            user_id=user_profile.user_id,
            memory=context.memory
        )
        return result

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
