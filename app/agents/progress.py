from app.agents.base import BaseAgent
from app.core.schemas import AgentContext, AgentResult, ProgressMetrics, ProgressReport
from app.tools.progress_metrics import ProgressMetricsTool
from app.tools.tool_runner import ToolRunner

class ProgressAgent(BaseAgent):
    name = "progress_agent"
    description = "分析用户历史打卡、体重趋势和减脂执行情况"

    def __init__(
        self,
        tool_runner=None,
        metrics_tool=None,
    ):
        self.tool_runner = tool_runner or ToolRunner()
        self.metrics_tool = metrics_tool or ProgressMetricsTool()

    def run(self, task: str, context: AgentContext) -> AgentResult:
        daily_logs = context.memory.get("daily_logs", [])

        tool_result = self.tool_runner.run(
            tool=self.metrics_tool,
            parent_trace_id=context.current_trace_id,
            request_id=context.request_id,
            metadata={
                "called_by": self.name,
                "purpose": "progress_analysis",
            },
            daily_logs=daily_logs,
        )

        if not tool_result.success:
            return AgentResult(
                agent_name=self.name,
                success=False,
                message="进度指标计算失败",
                error=tool_result.error,
                request_id=context.request_id,
            )

        metrics = ProgressMetrics.model_validate(tool_result.data)

        observations: list[str] = []
        next_actions: list[str] = []
        warnings: list[str] = []

        if metrics.data_quality == "insufficient":
            summary = "当前有效体重记录不足，暂时无法判断趋势。"
            observations.append("至少需要两条不同日期的体重记录，才能计算阶段变化。")
            next_actions.append("继续记录每日体重、饮食和运动，优先积累一周以上的数据。")

        elif metrics.data_quality == "preliminary":
            summary = "已经积累了一些体重记录，但观察周期较短，目前只能作为初步参考。"
            observations.append(
                f"当前记录跨度为 {metrics.period_days} 天，"
                f"阶段变化约为 {metrics.weight_change_kg:.2f} kg。"
            )
            next_actions.append(
                "继续记录至至少7天，并积累3条以上体重数据后再判断趋势。"
            )

        elif metrics.trend == "decreasing":
            summary = "最近体重整体呈下降趋势。"
            observations.append(
                f"阶段体重变化约为 {metrics.weight_change_kg:.2f} kg。"
            )
            observations.append(
                f"按当前区间估算，每周变化约为 {metrics.weekly_rate_kg:.2f} kg。"
            )
            next_actions.append("继续保持当前执行节奏，重点观察一周趋势，不必纠结单日波动。")

        elif metrics.trend == "stable":
            summary = "最近体重整体较稳定，可能需要继续观察是否进入平台期。"
            observations.append(
                f"按当前区间估算，每周变化约为 {metrics.weekly_rate_kg:.2f} kg。"
            )
            next_actions.append("继续记录饮食和运动，检查热量摄入、训练频率和睡眠是否稳定。")

        else:
            summary = "最近体重整体呈上升趋势。"
            observations.append(
                f"阶段体重变化约为 {metrics.weight_change_kg:.2f} kg。"
            )
            observations.append(
                f"按当前区间估算，每周变化约为 {metrics.weekly_rate_kg:.2f} kg。"
            )
            next_actions.append("先复盘近几天饮食、运动和作息，确认是否存在摄入增加或活动减少。")

        if (
            metrics.data_quality == "reliable"
            and metrics.weekly_rate_kg is not None
            and metrics.weekly_rate_kg < -1.0
        ):
            warnings.append("体重下降速度偏快，如伴随不适，建议及时咨询专业医护人员。")

        report = ProgressReport(
            summary=summary,
            metrics=metrics,
            observations=observations,
            next_actions=next_actions,
            warnings=warnings,
        )

        context.memory["last_progress_report"] = report.model_dump()

        return AgentResult(
            agent_name=self.name,
            success=True,
            message=report.summary,
            data={"report": report.model_dump()},
            request_id=context.request_id,
        )