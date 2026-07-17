import uuid
import time
from datetime import datetime
from typing import Optional, Dict, Any
from app.tools.base import BaseTool
from app.core.schemas import ToolResult, ToolTrace

class ToolRunner:
    def __init__(self):
        self.traces: list[ToolTrace] = []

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

        try:
            output = tool.execute(**kwargs)
            res = ToolResult(
                tool_name=tool.name,
                success=True,
                data=output
            )
            success_flag = True
            err_info = None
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
        self.traces.append(trace_item)

        return res


    def get_traces(self, request_id: str) -> list:
        return [
            trace for trace in self.traces
            if trace.request_id == request_id
        ]

