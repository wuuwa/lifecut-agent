from typing import Dict
from uuid import uuid4

from app.core.schemas import UserProfile, AgentResult, AgentContext
from app.harness.memory_store import MemoryStore
from app.harness.registry import AgentRegistry
from app.harness.runner import AgentRunner



class LifeCutService:
    def __init__(
        self,
        registry: AgentRegistry,
        agent_runner: AgentRunner,
        memory_store: MemoryStore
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
