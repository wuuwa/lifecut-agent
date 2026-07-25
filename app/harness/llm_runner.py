import uuid
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime
from typing import Optional, Dict, Any
from app.core.schemas import LLMResult, LLMTrace
from app.core.errors import ModelError, TimeoutError
from app.core.runtime import (
    ErrorModel,
    EventEmitter,
    ExecutionPolicy,
    OperationTracker,
    RuntimeBudget,
    TraceSink,
    sleep_before_retry,
)


class LLMRunner:

    def __init__(
        self,
        policy: ExecutionPolicy | None = None,
        trace_sink: TraceSink | None = None,
        error_model: ErrorModel | None = None,
        event_emitter: EventEmitter | None = None,
        budget: RuntimeBudget | None = None,
        operation_tracker: OperationTracker | None = None,
    ):
        self.policy = policy or ExecutionPolicy()
        self.trace_sink = trace_sink or TraceSink()
        self.error_model = error_model or ErrorModel()
        self.event_emitter = event_emitter or EventEmitter()
        self.budget = budget or RuntimeBudget()
        self.operation_tracker = operation_tracker or OperationTracker()
        self.traces = self.trace_sink.llm_traces

    def generate(
        self,
        client,
        system_prompt: str,
        user_prompt: str,
        parent_trace_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        request_id: str | None = None,
    ) -> LLMResult:
        trace_id = str(uuid.uuid4())
        start_dt = datetime.now()
        start_perf = time.perf_counter()
        meta = metadata if metadata is not None else {}

        # 提前初始化变量，防止异常时报变量未定义
        text = ""
        success = False
        error = None
        model = getattr(client, "model", "unknown")

        self.event_emitter.emit(
            "step_started",
            request_id=request_id,
            trace_id=trace_id,
            parent_trace_id=parent_trace_id,
            name=model,
            kind="llm",
            attempt=1,
            metadata=meta,
        )

        try:
            self.budget.consume(
                request_id,
                "llm",
                self.policy.max_llm_calls,
            )
            operation_id = meta.get("operation_id")
            self.operation_tracker.ensure_not_completed(operation_id)

            for attempt in range(1, self.policy.max_retries + 2):
                try:
                    text = self._call_with_timeout(
                        callable_obj=client.generate,
                        timeout_seconds=self.policy.timeout_seconds,
                        name=f"LLM {model}",
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                    )

                    success = True
                    llm_result = LLMResult(
                        success=True,
                        text=text,
                        model=model
                    )
                    self.operation_tracker.mark_completed(operation_id)
                    break
                except Exception as exc:
                    wrapped_exc = (
                        exc
                        if isinstance(exc, TimeoutError)
                        else ModelError(str(exc))
                    )

                    retryable = isinstance(wrapped_exc, TimeoutError)
                    can_retry = (
                        retryable
                        and getattr(client, "idempotent", True)
                        and attempt <= self.policy.max_retries
                    )

                    if can_retry:
                        self.event_emitter.emit(
                            "step_retried",
                            request_id=request_id,
                            trace_id=trace_id,
                            parent_trace_id=parent_trace_id,
                            name=model,
                            kind="llm",
                            attempt=attempt,
                            metadata=meta,
                            error=self.error_model.normalize(
                                wrapped_exc,
                                kind="llm",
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
            error = str(exc)
            llm_result = LLMResult(
                success=False,
                model=model,
                error=error
            )

        # 计算耗时
        end_dt = datetime.now()
        end_perf = time.perf_counter()
        duration_ms = (end_perf - start_perf) * 1000

        # 统计输入输出字符数
        prompt_chars = len(system_prompt) + len(user_prompt)
        output_chars = len(text) if success else 0

        # 写入Trace记录
        trace_item = LLMTrace(
            trace_id=trace_id,
            model=model,
            success=success,
            started_at=start_dt,
            ended_at=end_dt,
            duration_ms=duration_ms,
            prompt_chars=prompt_chars,
            output_chars=output_chars,
            error=error,
            parent_trace_id=parent_trace_id,
            metadata=meta,
            request_id=request_id
        )
        self.trace_sink.append_llm(trace_item)

        self.event_emitter.emit(
            "step_succeeded" if success else "step_failed",
            request_id=request_id,
            trace_id=trace_id,
            parent_trace_id=parent_trace_id,
            name=model,
            kind="llm",
            metadata=meta,
            error=self.error_model.normalize(
                Exception(error),
                kind="llm",
                retryable=False,
            ) if error else None,
        )

        return llm_result

    def get_traces(self, request_id: str) -> list:
        return self.trace_sink.get_llm_traces(request_id)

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

