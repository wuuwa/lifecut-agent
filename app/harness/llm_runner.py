import uuid
import time
from datetime import datetime
from typing import Optional, Dict, Any
from app.core.schemas import LLMResult, LLMTrace
from collections import deque
from typing import Deque

class LLMRunner:


    def __init__(self):
        self.traces: list[LLMTrace] = []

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

        try:
            text = client.generate(system_prompt=system_prompt, user_prompt=user_prompt)
            success = True
            llm_result = LLMResult(
                success=True,
                text=text,
                model=model
            )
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
        self.traces.append(trace_item)

        return llm_result

    def get_traces(self, request_id: str) -> list:
        return [
            trace for trace in self.traces
            if trace.request_id == request_id
        ]

