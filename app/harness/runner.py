import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime

from app.core.schemas import AgentResult, AgentTrace
from app.core.errors import TimeoutError
from app.core.runtime import (
    ErrorModel,
    EventEmitter,
    ExecutionPolicy,
    OperationTracker,
    RuntimeBudget,
    TraceSink,
    sleep_before_retry,
)
from app.harness.guardrails import InputGuardrail, OutputGuardrail, SafetyGuardrails


class AgentRunner:


    def __init__(
        self,
        policy: ExecutionPolicy | None = None,
        trace_sink: TraceSink | None = None,
        error_model: ErrorModel | None = None,
        event_emitter: EventEmitter | None = None,
        budget: RuntimeBudget | None = None,
        operation_tracker: OperationTracker | None = None,
    ):
        self.guardrails = SafetyGuardrails()
        self.input_guardrail = InputGuardrail()
        self.output_guardrail = OutputGuardrail()
        self.policy = policy or ExecutionPolicy()
        self.trace_sink = trace_sink or TraceSink()
        self.error_model = error_model or ErrorModel()
        self.event_emitter = event_emitter or EventEmitter()
        self.budget = budget or RuntimeBudget()
        self.operation_tracker = operation_tracker or OperationTracker()
        self.traces = self.trace_sink.agent_traces

    def _collect_text(self, value) -> str:
        """递归从字典/列表/字符串中提取全部文本内容"""
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            parts = []
            for v in value.values():
                parts.append(self._collect_text(v))
            return " ".join(parts)
        if isinstance(value, list):
            parts = []
            for item in value:
                parts.append(self._collect_text(item))
            return " ".join(parts)
        # 非容器、非字符串直接返回空
        return ""

    def _apply_guardrails(self, result: AgentResult) -> AgentResult:
        # 拼接message + data内所有文本，做整体安全扫描
        all_text = result.message + " " + self._collect_text(result.data)
        guardrail_res = self.output_guardrail.check(all_text)

        # 写入校验结果到data
        try:
            result.data["guardrails"] = guardrail_res.model_dump()
        except AttributeError:
            result.data["guardrails"] = guardrail_res.dict()

        # 存在违规项，追加提示文案，不修改success状态
        if not guardrail_res.passed:
            result.message += "（已检测到安全风险，请检查 guardrails）"

        return result

    def run(self, agent, task, context, parent_trace_id: str | None = None, metadata: dict | None = None):

        # 1. 生成唯一追踪ID
        trace_id = str(uuid.uuid4())
        if parent_trace_id is None:
            parent_trace_id = context.current_trace_id
        is_root_run = parent_trace_id is None
        # 2. 记录开始时间字符串（可读时间）
        started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
        # 3. 记录时间戳，用于计算耗时
        start_time = time.perf_counter()

        result: AgentResult
        success: bool
        error: str | None = None

        # 保存上下文旧trace，执行完恢复，防止污染上层上下文
        old_trace_id = context.current_trace_id
        context.current_trace_id = trace_id

        trace_metadata = metadata or {}

        if is_root_run:
            self.event_emitter.emit(
                "run_started",
                request_id=context.request_id,
                trace_id=trace_id,
                name=agent.name,
                kind="agent",
                metadata=trace_metadata,
            )

        self.event_emitter.emit(
            "step_started",
            request_id=context.request_id,
            trace_id=trace_id,
            parent_trace_id=parent_trace_id,
            name=agent.name,
            kind="agent",
            attempt=1,
            metadata=trace_metadata,
        )

        try:
            input_guardrail_res = self.input_guardrail.check(
                task,
                user_profile=context.user_profile,
            )
            trace_metadata = {
                **trace_metadata,
                "input_guardrail": input_guardrail_res.model_dump(),
            }

            if not input_guardrail_res.passed:
                raise ValueError(
                    "输入安全校验失败："
                    + "；".join(input_guardrail_res.violations)
                )

            self.budget.consume(
                context.request_id,
                "agent",
                self.policy.max_agent_calls,
            )
            operation_id = trace_metadata.get("operation_id")
            self.operation_tracker.ensure_not_completed(operation_id)

            last_exception = None
            for attempt in range(1, self.policy.max_retries + 2):
                try:
                    print(f"Running agent: {agent.name}")
                    result = self._call_with_timeout(
                        callable_obj=agent.run,
                        timeout_seconds=self.policy.timeout_seconds,
                        task=task,
                        context=context,
                        name=f"Agent {agent.name}",
                    )

                    # 给返回结果绑定trace_id
                    result.trace_id = trace_id
                    success = result.success
                    error = result.error

                    result = self._apply_guardrails(result)
                    result.request_id = context.request_id
                    if success:
                        self.operation_tracker.mark_completed(operation_id)
                    last_exception = None
                    break
                except Exception as exc:
                    last_exception = exc

                    retryable = isinstance(exc, TimeoutError)
                    can_retry = (
                        retryable
                        and getattr(agent, "idempotent", False)
                        and attempt <= self.policy.max_retries
                    )

                    if can_retry:
                        self.event_emitter.emit(
                            "step_retried",
                            request_id=context.request_id,
                            trace_id=trace_id,
                            parent_trace_id=parent_trace_id,
                            name=agent.name,
                            kind="agent",
                            attempt=attempt,
                            metadata=trace_metadata,
                            error=self.error_model.normalize(
                                exc,
                                kind="agent",
                                retryable=True,
                            ),
                        )
                        sleep_before_retry(
                            self.policy.retry_backoff,
                            attempt,
                        )
                        continue

                    raise exc

            if last_exception is not None:
                raise last_exception
        except Exception as e:
            # 捕获异常，构造失败结果
            success = False
            error = str(e)
            result = AgentResult(
                agent_name=agent.name,
                success=False,
                message=f"智能体运行异常：{error}",
                data={},
                error=error,
                trace_id=trace_id,
                request_id = context.request_id
            )

        finally:
            # 执行完毕恢复原来的trace_id
            context.current_trace_id = old_trace_id
            # 结束时间、计算耗时（毫秒）
            ended_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")
            end_time = time.perf_counter()
            duration_ms = (end_time - start_time) * 1000

            if agent.name == "supervisor_agent":
                supervisor_plan = context.memory.get("last_supervisor_plan")
                if supervisor_plan:
                    trace_metadata = {
                        **trace_metadata,
                        "supervisor_plan": supervisor_plan,
                    }

            # 构造追踪对象
            trace = AgentTrace(
                trace_id=trace_id,
                agent_name=agent.name,
                task=task,
                success=success,
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                error=error,
                parent_trace_id = parent_trace_id,
                metadata=trace_metadata,
                request_id = context.request_id
            )
            # 存入追踪列表
            self.trace_sink.append_agent(trace)

            event_type = "step_succeeded" if success else "step_failed"
            self.event_emitter.emit(
                event_type,
                request_id=context.request_id,
                trace_id=trace_id,
                parent_trace_id=parent_trace_id,
                name=agent.name,
                kind="agent",
                metadata=trace_metadata,
                error=self.error_model.normalize(
                    Exception(error),
                    kind="agent",
                    retryable=False,
                ) if error else None,
            )

            if is_root_run:
                self.event_emitter.emit(
                    "run_completed",
                    request_id=context.request_id,
                    trace_id=trace_id,
                    name=agent.name,
                    kind="agent",
                    metadata={
                        **trace_metadata,
                        "success": success,
                        "duration_ms": duration_ms,
                    },
                    error=self.error_model.normalize(
                        Exception(error),
                        kind="agent",
                        retryable=False,
                    ) if error else None,
                )

        print(f"Agent finished: {agent.name}")
        return result

    def get_traces(self, request_id: str) -> list:
        return self.trace_sink.get_agent_traces(request_id)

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
        except Exception:
            raise
        except BaseException:
            raise
        finally:
            if not future.done():
                future.cancel()
                executor.shutdown(wait=False, cancel_futures=True)
            else:
                executor.shutdown(wait=True)
