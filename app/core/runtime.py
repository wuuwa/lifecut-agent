import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from app.core.errors import BudgetExceededError
from app.core.schemas import AgentTrace, LLMTrace, ToolTrace


class ExecutionPolicy(BaseModel):
    timeout_seconds: float = 30.0
    max_retries: int = 0
    retry_backoff: float = 0.2
    max_agent_calls: int = 20
    max_tool_calls: int = 50
    max_llm_calls: int = 20


class RuntimeEvent(BaseModel):
    event_type: str
    request_id: str | None = None
    trace_id: str | None = None
    parent_trace_id: str | None = None
    name: str | None = None
    kind: str | None = None
    attempt: int = 1
    metadata: dict[str, Any] = Field(default_factory=dict)
    error: dict[str, Any] | None = None
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class ErrorModel:
    def normalize(
        self,
        error: Exception,
        *,
        kind: str,
        retryable: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "type": getattr(error, "error_type", error.__class__.__name__),
            "message": str(error),
            "kind": kind,
            "retryable": retryable,
            "metadata": metadata or {},
        }


class EventEmitter:
    def __init__(self):
        self.events: list[RuntimeEvent] = []

    def emit(
        self,
        event_type: str,
        *,
        request_id: str | None = None,
        trace_id: str | None = None,
        parent_trace_id: str | None = None,
        name: str | None = None,
        kind: str | None = None,
        attempt: int = 1,
        metadata: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
    ) -> RuntimeEvent:
        event = RuntimeEvent(
            event_type=event_type,
            request_id=request_id,
            trace_id=trace_id,
            parent_trace_id=parent_trace_id,
            name=name,
            kind=kind,
            attempt=attempt,
            metadata=metadata or {},
            error=error,
        )
        self.events.append(event)
        return event

    def get_events(self, request_id: str) -> list[RuntimeEvent]:
        return [
            event
            for event in self.events
            if event.request_id == request_id
        ]


class TraceSink:
    def __init__(self):
        self.agent_traces: list[AgentTrace] = []
        self.tool_traces: list[ToolTrace] = []
        self.llm_traces: list[LLMTrace] = []

    def append_agent(self, trace: AgentTrace) -> None:
        self.agent_traces.append(trace)

    def append_tool(self, trace: ToolTrace) -> None:
        self.tool_traces.append(trace)

    def append_llm(self, trace: LLMTrace) -> None:
        self.llm_traces.append(trace)

    def get_agent_traces(self, request_id: str) -> list[AgentTrace]:
        return [
            trace
            for trace in self.agent_traces
            if trace.request_id == request_id
        ]

    def get_tool_traces(self, request_id: str) -> list[ToolTrace]:
        return [
            trace
            for trace in self.tool_traces
            if trace.request_id == request_id
        ]

    def get_llm_traces(self, request_id: str) -> list[LLMTrace]:
        return [
            trace
            for trace in self.llm_traces
            if trace.request_id == request_id
        ]


class RuntimeBudget:
    def __init__(self):
        self._counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {"agent": 0, "tool": 0, "llm": 0}
        )

    def consume(
        self,
        request_id: str | None,
        kind: str,
        limit: int,
    ) -> int:
        rid = request_id or "__unknown__"
        self._counts[rid][kind] += 1
        current = self._counts[rid][kind]

        if current > limit:
            raise BudgetExceededError(
                f"{kind} 调用次数超过限制：{current}/{limit}"
            )

        return current

    def snapshot(self, request_id: str | None) -> dict[str, int]:
        return dict(self._counts[request_id or "__unknown__"])

    def reset(self, request_id: str | None) -> None:
        self._counts.pop(request_id or "__unknown__", None)


class OperationTracker:
    def __init__(self):
        self.completed_operations: set[str] = set()

    def ensure_not_completed(self, operation_id: str | None) -> None:
        if operation_id and operation_id in self.completed_operations:
            from app.core.errors import PolicyViolationError

            raise PolicyViolationError(f"operation_id 已完成，拒绝重复提交：{operation_id}")

    def mark_completed(self, operation_id: str | None) -> None:
        if operation_id:
            self.completed_operations.add(operation_id)


def sleep_before_retry(backoff: float, attempt: int) -> None:
    if backoff <= 0:
        return

    time.sleep(backoff * attempt)
