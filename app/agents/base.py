from abc import ABC, abstractmethod

from app.core.schemas import AgentContext, AgentResult


class BaseAgent(ABC):
    name: str
    description: str
    idempotent: bool = False

    @abstractmethod
    def run(self, task: str, context: AgentContext) -> AgentResult:
        pass
