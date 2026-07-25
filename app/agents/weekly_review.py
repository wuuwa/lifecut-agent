from datetime import date, timedelta

from app.agents.base import BaseAgent
from app.core.schemas import (
    AgentContext,
    AgentResult,
    DecisionEvidence,
    InterventionPlan,
    WeeklyReviewReport,
)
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
        packet = context.context_packet or {}
        daily_logs = context.memory.get("daily_logs", [])
        progress_report = packet.get("progress") or context.memory.get("last_progress_report", {})
        nutrition_candidate = packet.get("nutrition_candidate", {})
        workout_candidate = packet.get("workout_candidate", {})
        nutrition_advice = (
            nutrition_candidate.get("data", {}).get("advice", {})
            if isinstance(nutrition_candidate, dict)
            else {}
        ) or context.memory.get("last_nutrition_advice", {})
        workout_advice = (
            workout_candidate.get("data", {}).get("advice", {})
            if isinstance(workout_candidate, dict)
            else {}
        ) or context.memory.get("last_workout_advice", {})
        intervention_plans = context.memory.get("intervention_plans", [])
        previous_plan = packet.get("previous_plan") or (intervention_plans[-1] if intervention_plans else None)

        metrics = progress_report.get("metrics", {})
        data_quality = metrics.get("data_quality", "insufficient")
        trend = metrics.get("trend", "insufficient_data")
        progress_summary = progress_report.get(
            "summary",
            "暂时没有可用的进度分析",
        )

        reviewed_log_days = len(daily_logs)
        warnings: list[str] = []
        recent_logs = self._recent_logs(daily_logs, days=7)
        valid_weight_logs = [
            item
            for item in recent_logs
            if item.get("weight_kg") is not None
        ]
        workout_logs = [
            item
            for item in recent_logs
            if item.get("workout")
        ]
        log_completion_rate = min(len(recent_logs) / 7, 1.0)
        adherence_score = round(log_completion_rate, 2)
        outcome_score = self._calculate_outcome_score(metrics)
        evidence_ids = self._build_evidence_ids(
            recent_logs=recent_logs,
            valid_weight_logs=valid_weight_logs,
            progress_report=progress_report,
            previous_plan=previous_plan,
        )
        safety_constraints = self._build_safety_constraints(
            context=context,
            progress_report=progress_report,
        )

        if data_quality in ("insufficient", "preliminary"):
            nutrition_adjustment = "暂不调整饮食目标，继续保持规律记录。"
            workout_adjustment = "暂不提高训练量，先保持当前频率。"
            decision = "keep"
            decision_reason = (
                f"数据仍不足，过去7天仅有 {len(valid_weight_logs)} 条有效体重记录，"
                "当前只适合维持并继续观察。"
            )
        elif trend == "decreasing":
            nutrition_adjustment = "维持当前饮食策略，不额外扩大热量缺口。"
            workout_adjustment = "维持当前训练频率，优先保证恢复和持续性。"
            decision = "keep"
            decision_reason = "体重趋势已有下降信号，优先保持当前策略，避免过度扩大热量缺口。"
        elif trend == "stable":
            nutrition_adjustment = "复盘零食、饮料和份量，优先只调整一个饮食变量。"
            workout_adjustment = "可以增加一次低强度活动，暂不同时大幅增加训练量。"
            decision = "adjust"
            decision_reason = "数据质量可靠但趋势偏稳定，适合做小幅、单变量调整。"
        else:
            nutrition_adjustment = "检查近期份量和高热量食物频率，避免采用极端节食补偿。"
            workout_adjustment = "恢复稳定活动频率，不建议通过高强度训练惩罚性补偿。"
            decision = "adjust"
            decision_reason = "趋势偏上升，需要复盘摄入和活动频率，但仍避免极端补偿。"

        if any("医护" in item or "专业" in item for item in safety_constraints):
            if decision == "adjust" and context.user_profile.injuries:
                decision = "pause"
                decision_reason = "存在伤病或高风险限制，暂缓提高运动负荷，先保证安全。"

        if metrics.get("weekly_rate_kg") is not None and metrics.get("weekly_rate_kg") < -1.0:
            decision = "pause"
            decision_reason = "下降速度偏快，暂停进一步扩大缺口，优先确认安全性。"
            warnings.append("体重下降速度偏快，本周不建议继续增加热量缺口或训练强度。")

        next_week_focus = [
            "至少完成5天打卡",
            "保持规律饮食和运动",
            "以一周趋势判断效果，不追逐单日体重变化",
        ]

        packet_profile = packet.get("profile", {})
        recent_logs_summary = packet.get("recent_logs_summary", {})
        packet_safety_constraints = packet.get("safety_constraints", safety_constraints)
        user_goal = packet_profile.get("goal") or context.user_profile.goal or "未设置目标"
        last_nutrition_summary = nutrition_advice.get("summary", "暂无最近饮食建议")
        last_workout_summary = workout_advice.get("summary", "暂无最近运动建议")
        previous_plan_id = previous_plan.get("plan_id") if previous_plan else "none"
        previous_plan_version = previous_plan.get("version") if previous_plan else 0

        version = len(intervention_plans) + 1
        next_plan = InterventionPlan(
            version=version,
            baseline_window="past_7_days",
            evidence_ids=evidence_ids,
            nutrition_actions=[nutrition_adjustment],
            workout_actions=[workout_adjustment],
            safety_constraints=safety_constraints,
            expected_outcome=self._expected_outcome_for_decision(decision),
            status="active" if decision in ("keep", "adjust") else decision,
        )

        evidence = [
            DecisionEvidence(
                decision=decision,
                evidence=evidence_ids,
                reason=decision_reason,
            )
        ]

        system_prompt = (
            "你是健康减脂周报助手。"
            "只能根据提供的数据生成简洁复盘，不得编造数据，"
            "不得建议极端节食或惩罚性运动。"
            "你必须体现 Decision、Evidence 和 Reason。"
        )

        user_prompt = (
            f"用户目标：{user_goal}\n"
            f"最近日志摘要：{recent_logs_summary}\n"
            f"本次复盘打卡天数：{recent_logs_summary.get('log_days', reviewed_log_days) if isinstance(recent_logs_summary, dict) else reviewed_log_days}\n"
            f"过去7天打卡完成率：{adherence_score}\n"
            f"过去7天有效体重记录：{recent_logs_summary.get('weight_entries', len(valid_weight_logs)) if isinstance(recent_logs_summary, dict) else len(valid_weight_logs)}\n"
            f"最近运动频率：{recent_logs_summary.get('workout_days', len(workout_logs)) if isinstance(recent_logs_summary, dict) else len(workout_logs)} 次/7天\n"
            f"进度总结：{packet.get('progress', {}).get('summary', progress_summary) if isinstance(packet.get('progress', {}), dict) else progress_summary}\n"
            f"数据质量：{data_quality}\n"
            f"趋势：{trend}\n"
            f"上一版计划：plan_id={previous_plan_id}, version={previous_plan_version}\n"
            f"饮食调整方向：{nutrition_adjustment}\n"
            f"运动调整方向：{workout_adjustment}\n"
            f"最近饮食建议：{last_nutrition_summary}\n"
            f"最近运动建议：{last_workout_summary}\n"
            f"决策：{decision}\n"
            f"证据：{', '.join(evidence_ids)}\n"
            f"理由：{decision_reason}\n"
            f"安全限制：{'；'.join(packet_safety_constraints) if packet_safety_constraints else '无特殊限制'}\n"
            "请生成一段简洁、自然、适合用户阅读的每周复盘摘要，并包含 Decision、Evidence、Reason。"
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
            summary = (
                f"Decision: {decision}\n"
                f"Evidence: {', '.join(evidence_ids)}\n"
                f"Reason: {decision_reason}\n"
                f"{progress_summary} 下周建议保持稳定执行，并继续积累记录。"
            )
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
            adherence_score=adherence_score,
            outcome_score=outcome_score,
            decision=decision,
            evidence=evidence,
            next_plan=next_plan,
        )

        context.memory["intervention_plans"] = [
            *intervention_plans,
            next_plan.model_dump(),
        ]
        context.memory["last_intervention_plan"] = next_plan.model_dump()
        context.memory["last_weekly_review"] = report.model_dump()

        return AgentResult(
            agent_name=self.name,
            success=True,
            message=report.summary,
            data={"report": report.model_dump()},
            request_id=context.request_id,
        )

    def _recent_logs(self, daily_logs: list[dict], days: int) -> list[dict]:
        today = date.today()
        start_date = today - timedelta(days=days - 1)
        result = []

        for item in daily_logs:
            try:
                item_date = date.fromisoformat(item.get("date", ""))
            except ValueError:
                continue

            if start_date <= item_date <= today:
                result.append(item)

        return sorted(result, key=lambda item: item.get("date", ""))

    def _build_evidence_ids(
        self,
        recent_logs: list[dict],
        valid_weight_logs: list[dict],
        progress_report: dict,
        previous_plan: dict | None,
    ) -> list[str]:
        evidence_ids = []

        for index, item in enumerate(recent_logs, start=1):
            date_text = item.get("date", f"unknown_{index}")
            evidence_ids.append(f"log_{date_text}")

        for item in valid_weight_logs:
            evidence_ids.append(f"weight_{item.get('date')}")

        if progress_report:
            metrics = progress_report.get("metrics", {})
            data_quality = metrics.get("data_quality", "unknown")
            evidence_ids.append(f"progress_report_{data_quality}")

        if previous_plan:
            evidence_ids.append(
                f"intervention_plan_v{previous_plan.get('version', 'unknown')}"
            )

        return list(dict.fromkeys(evidence_ids))

    def _calculate_outcome_score(self, metrics: dict) -> float | None:
        if metrics.get("data_quality") != "reliable":
            return None

        weekly_rate = metrics.get("weekly_rate_kg")
        if weekly_rate is None:
            return None

        if -1.0 <= weekly_rate <= -0.1:
            return 1.0

        if -1.5 <= weekly_rate < -1.0:
            return 0.4

        if -0.1 < weekly_rate <= 0.2:
            return 0.6

        return 0.3

    def _build_safety_constraints(
        self,
        context: AgentContext,
        progress_report: dict,
    ) -> list[str]:
        constraints = [
            "不得建议极端节食或惩罚性运动",
            "不基于单日体重波动做大幅调整",
        ]

        if context.user_profile.age is not None and context.user_profile.age < 18:
            constraints.append("未成年人需避免激进减脂，建议监护人与专业人士参与")

        if context.user_profile.injuries:
            constraints.append("存在伤病限制，不提高训练强度，避免诱发疼痛动作")

        warnings = progress_report.get("warnings", [])
        constraints.extend(warnings)

        return list(dict.fromkeys(constraints))

    def _expected_outcome_for_decision(self, decision: str) -> str:
        if decision == "keep":
            return "继续积累至少7天记录，观察体重、饮食和运动执行趋势是否稳定。"

        if decision == "adjust":
            return "只调整一个饮食或运动变量，下一周评估完成率和体重趋势变化。"

        if decision == "pause":
            return "暂停加码调整，优先确认身体状态和恢复情况。"

        return "建议咨询专业人士后再继续推进减脂计划。"
