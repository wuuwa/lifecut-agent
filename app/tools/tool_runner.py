import uuid
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime
from typing import Optional, Dict, Any

from app.tools.base import BaseTool
from app.core.schemas import ToolResult, ToolTrace
from app.core.errors import TimeoutError, ToolExecutionError
from app.core.runtime import (
    ErrorModel,
    EventEmitter,
    ExecutionPolicy,
    OperationTracker,
    RuntimeBudget,
    TraceSink,
    sleep_before_retry,
)
from app.harness.guardrails import ToolGuardrail
from app.tools.tool_policy import ToolPolicy


class ToolRunner:
    def __init__(
        self,
        policy: ExecutionPolicy | None = None,
        trace_sink: TraceSink | None = None,
        error_model: ErrorModel | None = None,
        event_emitter: EventEmitter | None = None,
        budget: RuntimeBudget | None = None,
        tool_policy: ToolPolicy | None = None,
        operation_tracker: OperationTracker | None = None,
    ):
        self.policy = policy or ExecutionPolicy()
        self.trace_sink = trace_sink or TraceSink()
        self.error_model = error_model or ErrorModel()
        self.event_emitter = event_emitter or EventEmitter()
        self.budget = budget or RuntimeBudget()
        self.tool_policy = tool_policy or ToolPolicy()
        self.operation_tracker = operation_tracker or OperationTracker()
        self.tool_guardrail = ToolGuardrail()
        self.traces = self.trace_sink.tool_traces

    def run(
        self,
        tool: BaseTool,
        parent_trace_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        request_id: str | None = None,
        **kwargs
    ) -> ToolResult:
        trace_id = str(uuid.uuid4())
        start_dt = datetime.now()
        start_perf = time.perf_counter()
        meta = metadata if metadata is not None else {}
        success_flag = False
        err_info = None

        self.event_emitter.emit(
            "step_started",
            request_id=request_id,
            trace_id=trace_id,
            parent_trace_id=parent_trace_id,
            name=tool.name,
            kind="tool",
            attempt=1,
            metadata=meta,
        )

        try:
            self.budget.consume(
                request_id,
                "tool",
                self.policy.max_tool_calls,
            )
            called_by = meta.get("called_by")
            human_confirmed = bool(meta.get("human_confirmed", False))
            tool_guardrail_res = self.tool_guardrail.check(
                tool=tool,
                called_by=called_by,
                kwargs=kwargs,
            )
            meta = {
                **meta,
                "tool_guardrail": tool_guardrail_res.model_dump(),
            }
            if not tool_guardrail_res.passed:
                raise ToolExecutionError(
                    "Tool安全校验失败："
                    + "；".join(tool_guardrail_res.violations)
                )

            validated_kwargs = self.tool_policy.validate_call(
                tool,
                kwargs,
                called_by=called_by,
                human_confirmed=human_confirmed,
            )
            operation_id = meta.get("operation_id")
            self.operation_tracker.ensure_not_completed(operation_id)

            for attempt in range(1, self.policy.max_retries + 2):
                try:
                    output = self._call_with_timeout(
                        callable_obj=tool.execute,
                        timeout_seconds=self.policy.timeout_seconds,
                        name=f"Tool {tool.name}",
                        **validated_kwargs,
                    )
                    output = self.tool_policy.validate_output(
                        tool,
                        output,
                    )

                    res = ToolResult(
                        tool_name=tool.name,
                        success=True,
                        data=output
                    )
                    success_flag = True
                    err_info = None
                    self.operation_tracker.mark_completed(operation_id)
                    break
                except Exception as exc:
                    wrapped_exc = (
                        exc
                        if isinstance(exc, (TimeoutError, ToolExecutionError))
                        else ToolExecutionError(str(exc))
                    )

                    retryable = isinstance(wrapped_exc, TimeoutError)
                    can_retry = (
                        retryable
                        and getattr(tool, "idempotent", False)
                        and attempt <= self.policy.max_retries
                    )

                    if can_retry:
                        self.event_emitter.emit(
                            "step_retried",
                            request_id=request_id,
                            trace_id=trace_id,
                            parent_trace_id=parent_trace_id,
                            name=tool.name,
                            kind="tool",
                            attempt=attempt,
                            metadata=meta,
                            error=self.error_model.normalize(
                                wrapped_exc,
                                kind="tool",
                                retryable=True,
                            ),
                        )
                        sleep_before_retry(
                            self.policy.retry_backoff,
                            attempt,
                        )
                        continue

                    raise wrapped_exc
        except Exception as exc:
            err_info = str(exc)
            res = ToolResult(
                tool_name=tool.name,
                success=False,
                error=err_info
            )
            success_flag = False

        # 计算耗时
        end_dt = datetime.now()
        end_perf = time.perf_counter()
        duration_ms = (end_perf - start_perf) * 1000

        # 写入追踪日志
        trace_item = ToolTrace(
            trace_id=trace_id,
            tool_name=tool.name,
            success=success_flag,
            started_at=start_dt,
            ended_at=end_dt,
            duration_ms=duration_ms,
            error=err_info,
            parent_trace_id=parent_trace_id,
            metadata=meta,
            request_id=request_id
        )
        self.trace_sink.append_tool(trace_item)

        self.event_emitter.emit(
            "step_succeeded" if success_flag else "step_failed",
            request_id=request_id,
            trace_id=trace_id,
            parent_trace_id=parent_trace_id,
            name=tool.name,
            kind="tool",
            metadata=meta,
            error=self.error_model.normalize(
                Exception(err_info),
                kind="tool",
                retryable=False,
            ) if err_info else None,
        )

        return res


    def get_traces(self, request_id: str) -> list:
        return self.trace_sink.get_tool_traces(request_id)

    def _call_with_timeout(
        self,
        callable_obj,
        timeout_seconds: float,
        name: str,
        **kwargs,
    ):
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(callable_obj, **kwargs)
        try:
            return future.result(timeout=timeout_seconds)
        except FutureTimeoutError as exc:
            raise TimeoutError(f"{name} 超时：超过 {timeout_seconds:.2f}s") from exc
        finally:
            if not future.done():
                future.cancel()
                executor.shutdown(wait=False, cancel_futures=True)
            else:
                executor.shutdown(wait=True)

