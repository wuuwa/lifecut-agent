from abc import ABC, abstractmethod

from app.core.schemas import AgentContext, AgentResult


class BaseAgent(ABC):
    name: str
    description: str

    @abstractmethod
    def run(self, task: str, context: AgentContext) -> AgentResult:
        pass