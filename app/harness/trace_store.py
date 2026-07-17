import json
from pathlib import Path
from app.core.schemas import AgentTrace


class TraceStore:
    def __init__(self, file_path: str = "runs/traces.jsonl"):
        self.file_path = file_path

    def save_trace(self, trace: AgentTrace) -> None:
        # 1. 自动创建父文件夹 runs/，不存在就新建
        parent_dir = Path(self.file_path).parent
        parent_dir.mkdir(parents=True, exist_ok=True)

        # 2. 兼容 Pydantic v2 / v1 序列化
        try:
            trace_data = trace.model_dump()
        except AttributeError:
            trace_data = trace.dict()

        # 3. 追加一行 JSON 写入 jsonl 文件
        with open(self.file_path, "a", encoding="utf-8") as f:
            line = json.dumps(trace_data, ensure_ascii=False)
            f.write(line + "\n")

    def save_many(self, traces: list[AgentTrace]) -> None:
        for trace in traces:
            self.save_trace(trace)

    def pretty_print(self, traces: list[AgentTrace]) -> None:
        """格式化打印所有trace日志，分行展示"""
        print("\n========== Agent Trace List ==========\n")
        for item in traces:
            print(f"[{item.agent_name}] success={item.success} duration={item.duration_ms:.2f}ms")
            print(f"trace_id={item.trace_id}")
            print(f"parent_trace_id={item.parent_trace_id}")
            print(f"metadata={item.metadata}")
            print("-" * 40)

