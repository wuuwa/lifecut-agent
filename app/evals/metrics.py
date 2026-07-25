from typing import Iterable

from app.core.runtime import TraceSink


def micro_prf(
    expected_sets: Iterable[set[str]],
    actual_sets: Iterable[set[str]],
) -> dict[str, float]:
    true_positive = 0
    false_positive = 0
    false_negative = 0

    for expected, actual in zip(expected_sets, actual_sets):
        expected = expected - {"unknown"}
        actual = actual - {"unknown"}
        true_positive += len(expected & actual)
        false_positive += len(actual - expected)
        false_negative += len(expected - actual)

    precision = (
        true_positive / (true_positive + false_positive)
        if true_positive + false_positive
        else 1.0
    )
    recall = (
        true_positive / (true_positive + false_negative)
        if true_positive + false_negative
        else 1.0
    )
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def collect_runtime_metrics(
    trace_sink: TraceSink,
    request_id: str | None = None,
) -> dict[str, float | int]:
    agent_traces = trace_sink.agent_traces
    tool_traces = trace_sink.tool_traces
    llm_traces = trace_sink.llm_traces

    if request_id is not None:
        agent_traces = [
            trace
            for trace in agent_traces
            if trace.request_id == request_id
        ]
        tool_traces = [
            trace
            for trace in tool_traces
            if trace.request_id == request_id
        ]
        llm_traces = [
            trace
            for trace in llm_traces
            if trace.request_id == request_id
        ]

    root_traces = [
        trace
        for trace in agent_traces
        if trace.parent_trace_id is None
    ]
    prompt_chars = sum(trace.prompt_chars for trace in llm_traces)
    output_chars = sum(trace.output_chars for trace in llm_traces)
    successful_agents = sum(trace.success for trace in agent_traces)

    return {
        "agent_calls": len(agent_traces),
        "tool_calls": len(tool_traces),
        "llm_calls": len(llm_traces),
        "root_duration_ms": round(
            sum(trace.duration_ms for trace in root_traces),
            3,
        ),
        "agent_success_rate": round(
            successful_agents / len(agent_traces),
            4,
        ) if agent_traces else 1.0,
        "prompt_chars": prompt_chars,
        "output_chars": output_chars,
        # 当前LLM接口不返回usage，因此这里只能提供明确标注的估算值。
        "estimated_tokens": (prompt_chars + output_chars) // 2,
    }
