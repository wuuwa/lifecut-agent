from datetime import datetime
from typing import List, Dict, Any
from app.core.schemas import AgentTrace, ToolTrace, LLMTrace
from app.core.runtime import RuntimeEvent


class TraceTreeRenderer:
    def render(
            self,
            agent_traces: list[AgentTrace],
            tool_traces: list[ToolTrace],
            llm_traces: list[LLMTrace] | None = None,
            runtime_events: list[RuntimeEvent] | None = None,
    ) -> str:
        lines: List[str] = []
        nodes: List[Dict[str, Any]] = []
        llm_traces = llm_traces or []
        runtime_events = runtime_events or []

        # Agent节点
        for agt in agent_traces:
            nodes.append({
                "trace_id": agt.trace_id,
                "parent_trace_id": agt.parent_trace_id,
                "kind": "agent",
                "name": agt.agent_name,
                "success": agt.success,
                "duration_ms": agt.duration_ms,
                "sort_key": self._parse_time(agt.started_at),
            })

        # Tool节点
        for tlt in tool_traces:
            nodes.append({
                "trace_id": tlt.trace_id,
                "parent_trace_id": tlt.parent_trace_id,
                "kind": "tool",
                "name": tlt.tool_name,
                "success": tlt.success,
                "duration_ms": tlt.duration_ms,
                "sort_key": tlt.started_at,
            })

        # 新增LLM节点
        for llm_t in llm_traces:
            nodes.append({
                "trace_id": llm_t.trace_id,
                "parent_trace_id": llm_t.parent_trace_id,
                "kind": "llm",
                "name": llm_t.model,
                "success": llm_t.success,
                "duration_ms": llm_t.duration_ms,
                "sort_key": llm_t.started_at,
            })

        for event in runtime_events:
            if event.kind not in {"plan", "replan", "approval", "interrupt"}:
                continue

            event_id = event.trace_id or f"{event.event_type}:{event.created_at}"
            nodes.append({
                "trace_id": event_id,
                "parent_trace_id": event.parent_trace_id,
                "kind": event.kind,
                "name": self._event_name(event),
                "success": event.event_type not in {
                    "replan_rejected",
                    "replan_budget_exhausted",
                    "approval_rejected",
                },
                "duration_ms": 0.0,
                "sort_key": self._parse_iso_time(event.created_at),
            })

        # 后续children_map、递归render_node逻辑完全不变
        children_map: Dict[Any, List[Dict[str, Any]]] = {}
        for node in nodes:
            pid = node["parent_trace_id"]
            children_map.setdefault(pid, []).append(node)

        for children in children_map.values():
            children.sort(key=lambda node: node.get("sort_key") or datetime.min)

        def render_node(node: Dict[str, Any], depth: int):
            indent = "  " * depth
            status = "OK" if node["success"] else "ERROR"
            line = (
                f"{indent}[{node['kind']}] {node['name']} "
                f"status={status} duration={node['duration_ms']:.2f}ms"
            )
            lines.append(line)
            for child in children_map.get(node["trace_id"], []):
                render_node(child, depth + 1)

        for root_node in children_map.get(None, []):
            render_node(root_node, depth=0)

        return "\n".join(lines)

    def _parse_time(self, value: str) -> datetime:
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S.%f")
        except Exception:
            return datetime.min

    def _parse_iso_time(self, value: str) -> datetime:
        try:
            return datetime.fromisoformat(value).replace(tzinfo=None)
        except Exception:
            return datetime.min

    def _event_name(self, event: RuntimeEvent) -> str:
        metadata = event.metadata or {}

        if event.kind == "plan":
            revision = metadata.get("new_revision")
            return f"{event.event_type} revision={revision}"

        if event.kind in {"approval", "interrupt"}:
            approval_id = metadata.get("approval_id")
            new_revision = metadata.get("new_revision")
            if new_revision is not None:
                return f"{event.event_type} revision={new_revision} approval={approval_id}"
            return f"{event.event_type} approval={approval_id}"

        old_revision = metadata.get("old_revision")
        new_revision = metadata.get("new_revision")
        trigger_type = metadata.get("trigger_type")
        if new_revision is not None:
            return (
                f"{event.event_type} {trigger_type} "
                f"revision={old_revision}->{new_revision}"
            )

        return f"{event.event_type} {trigger_type} revision={old_revision}"

