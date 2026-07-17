from typing import List, Dict, Any
from app.core.schemas import AgentTrace, ToolTrace, LLMTrace


class TraceTreeRenderer:
    def render(
            self,
            agent_traces: list[AgentTrace],
            tool_traces: list[ToolTrace],
            llm_traces: list[LLMTrace] | None = None
    ) -> str:
        lines: List[str] = []
        nodes: List[Dict[str, Any]] = []
        llm_traces = llm_traces or []

        # Agent节点
        for agt in agent_traces:
            nodes.append({
                "trace_id": agt.trace_id,
                "parent_trace_id": agt.parent_trace_id,
                "kind": "agent",
                "name": agt.agent_name,
                "success": agt.success,
                "duration_ms": agt.duration_ms
            })

        # Tool节点
        for tlt in tool_traces:
            nodes.append({
                "trace_id": tlt.trace_id,
                "parent_trace_id": tlt.parent_trace_id,
                "kind": "tool",
                "name": tlt.tool_name,
                "success": tlt.success,
                "duration_ms": tlt.duration_ms
            })

        # 新增LLM节点
        for llm_t in llm_traces:
            nodes.append({
                "trace_id": llm_t.trace_id,
                "parent_trace_id": llm_t.parent_trace_id,
                "kind": "llm",
                "name": llm_t.model,
                "success": llm_t.success,
                "duration_ms": llm_t.duration_ms
            })

        # 后续children_map、递归render_node逻辑完全不变
        children_map: Dict[Any, List[Dict[str, Any]]] = {}
        for node in nodes:
            pid = node["parent_trace_id"]
            children_map.setdefault(pid, []).append(node)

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

