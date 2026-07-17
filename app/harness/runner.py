import time
import uuid
from datetime import datetime

from app.core.schemas import AgentResult, AgentTrace
from app.harness.guardrails import SafetyGuardrails


class AgentRunner:


    def __init__(self):
        self.guardrails = SafetyGuardrails()
        self.traces: list[AgentTrace] = []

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
        guardrail_res = self.guardrails.check_text(all_text)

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

        try:
            print(f"Running agent: {agent.name}")
            # 执行智能体
            result = agent.run(task=task, context=context)
            # 给返回结果绑定trace_id
            result.trace_id = trace_id
            success = result.success
            error = result.error

            result = self._apply_guardrails(result)
            result.request_id = context.request_id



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

            trace_metadata = metadata or {}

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
            self.traces.append(trace)

        print(f"Agent finished: {agent.name}")
        return result

    def get_traces(self, request_id: str) -> list:
        return [
            trace for trace in self.traces
            if trace.request_id == request_id
        ]
