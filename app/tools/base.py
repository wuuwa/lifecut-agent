from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, ConfigDict


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="allow")


class ToolOutput(BaseModel):
    model_config = ConfigDict(extra="allow")


class BaseTool(ABC):
    name: str
    description: str
    input_model: type[BaseModel] = ToolInput
    output_model: type[BaseModel] = ToolOutput
    risk_level: str = "low"
    allowed_agents: set[str] = set()
    requires_human_confirmation: bool = False
    idempotent: bool = False

    @abstractmethod
    def execute(self, **kwargs) -> dict[str, Any]:
        raise NotImplementedError
