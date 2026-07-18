from app.agents.base import BaseAgent
from app.core.schemas import AgentContext, AgentResult, WeeklyReviewReport
from app.harness.llm_runner import LLMRunner

class WeeklyReviewAgent(BaseAgent):
    name = "weekly_review_agent"
    description = "综合历史打卡和进度分析，生成每周复盘与下周调整方案"

    def __init__(
        self,
        llm_client,
        llm_runner: LLMRunner,
    ):
        self.llm_client = llm_client
        self.llm_runner = llm_runner

    def run(self, task: str, context: AgentContext) -> AgentResult:
        daily_logs = context.memory.get("daily_logs", [])
        progress_report = context.memory.get("last_progress_report", {})
        nutrition_advice = context.memory.get("last_nutrition_advice", {})
        workout_advice = context.memory.get("last_workout_advice", {})

        metrics = progress_report.get("metrics", {})
        data_quality = metrics.get("data_quality", "insufficient")
        trend = metrics.get("trend", "insufficient_data")
        progress_summary = progress_report.get(
            "summary",
            "暂时没有可用的进度分析",
        )

        reviewed_log_days = len(daily_logs)
        warnings: list[str] = []

        if data_quality in ("insufficient", "preliminary"):
            nutrition_adjustment = "暂不调整饮食目标，继续保持规律记录。"
            workout_adjustment = "暂不提高训练量，先保持当前频率。"
        elif trend == "decreasing":
            nutrition_adjustment = "维持当前饮食策略，不额外扩大热量缺口。"
            workout_adjustment = "维持当前训练频率，优先保证恢复和持续性。"
        elif trend == "stable":
            nutrition_adjustment = "复盘零食、饮料和份量，优先只调整一个饮食变量。"
            workout_adjustment = "可以增加一次低强度活动，暂不同时大幅增加训练量。"
        else:
            nutrition_adjustment = "检查近期份量和高热量食物频率，避免采用极端节食补偿。"
            workout_adjustment = "恢复稳定活动频率，不建议通过高强度训练惩罚性补偿。"

        next_week_focus = [
            "至少完成5天打卡",
            "保持规律饮食和运动",
            "以一周趋势判断效果，不追逐单日体重变化",
        ]

        user_goal = context.user_profile.goal or "未设置目标"
        last_nutrition_summary = nutrition_advice.get("summary", "暂无最近饮食建议")
        last_workout_summary = workout_advice.get("summary", "暂无最近运动建议")

        system_prompt = (
            "你是健康减脂周报助手。"
            "只能根据提供的数据生成简洁复盘，不得编造数据，"
            "不得建议极端节食或惩罚性运动。"
        )

        user_prompt = (
            f"用户目标：{user_goal}\n"
            f"本次复盘打卡天数：{reviewed_log_days}\n"
            f"进度总结：{progress_summary}\n"
            f"数据质量：{data_quality}\n"
            f"趋势：{trend}\n"
            f"饮食调整方向：{nutrition_adjustment}\n"
            f"运动调整方向：{workout_adjustment}\n"
            f"最近饮食建议：{last_nutrition_summary}\n"
            f"最近运动建议：{last_workout_summary}\n"
            "请生成一段简洁、自然、适合用户阅读的每周复盘摘要。"
        )

        llm_result = self.llm_runner.generate(
            client=self.llm_client,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            parent_trace_id=context.current_trace_id,
            request_id=context.request_id,
            metadata={
                "called_by": self.name,
                "purpose": "weekly_review_summary",
            },
        )

        if llm_result.success and llm_result.text.strip():
            summary = llm_result.text
        else:
            summary = f"{progress_summary} 下周建议保持稳定执行，并继续积累记录。"
            warnings.append("智能周报生成失败，已返回基础复盘")

        report = WeeklyReviewReport(
            summary=summary,
            data_quality=data_quality,
            reviewed_log_days=reviewed_log_days,
            progress_summary=progress_summary,
            nutrition_adjustment=nutrition_adjustment,
            workout_adjustment=workout_adjustment,
            next_week_focus=next_week_focus,
            warnings=warnings,
        )

        context.memory["last_weekly_review"] = report.model_dump()

        return AgentResult(
            agent_name=self.name,
            success=True,
            message=report.summary,
            data={"report": report.model_dump()},
            request_id=context.request_id,
        )