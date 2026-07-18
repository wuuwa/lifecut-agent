from typing import Any

from pydantic import BaseModel, ValidationError as PydanticValidationError

from app.core.errors import PolicyViolationError, ValidationError
from app.tools.base import BaseTool


class ToolPolicy:
    def __init__(
        self,
        known_tools: dict[str, BaseTool] | None = None,
        high_risk_levels: set[str] | None = None,
    ):
        self.known_tools = known_tools or {}
        self.high_risk_levels = high_risk_levels or {"high"}

    def register(self, tool: BaseTool) -> None:
        self.known_tools[tool.name] = tool

    def validate_call(
        self,
        tool: BaseTool,
        kwargs: dict[str, Any],
        *,
        called_by: str | None = None,
        human_confirmed: bool = False,
    ) -> dict[str, Any]:
        if tool is None or not getattr(tool, "name", None):
            raise PolicyViolationError("Tool 不存在或未声明 name")

        registered_tool = self.known_tools.get(tool.name)
        if self.known_tools and registered_tool is None:
            raise PolicyViolationError(f"Tool 未注册：{tool.name}")

        allowed_agents = getattr(tool, "allowed_agents", set())
        if allowed_agents and called_by not in allowed_agents:
            raise PolicyViolationError(
                f"{called_by or 'unknown_agent'} 无权限调用 Tool：{tool.name}"
            )

        risk_level = getattr(tool, "risk_level", "low")
        requires_confirmation = (
            risk_level in self.high_risk_levels
            or getattr(tool, "requires_human_confirmation", False)
        )
        if requires_confirmation and not human_confirmed:
            raise PolicyViolationError(
                f"高风险 Tool 需要人工确认：{tool.name}"
            )

        input_model = getattr(tool, "input_model", None)
        if input_model is None:
            return kwargs

        try:
            validated = input_model.model_validate(kwargs)
        except PydanticValidationError as exc:
            raise ValidationError(f"Tool 参数校验失败：{exc}") from exc

        if isinstance(validated, BaseModel):
            return validated.model_dump()

        return kwargs

    def validate_output(
        self,
        tool: BaseTool,
        output: dict[str, Any],
    ) -> dict[str, Any]:
        output_model = getattr(tool, "output_model", None)
        if output_model is None:
            return output

        try:
            validated = output_model.model_validate(output)
        except PydanticValidationError as exc:
            raise ValidationError(f"Tool 输出校验失败：{exc}") from exc

        if isinstance(validated, BaseModel):
            return validated.model_dump()

        return output
