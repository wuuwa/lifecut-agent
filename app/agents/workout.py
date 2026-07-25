from app.agents.base import BaseAgent
from app.core.schemas import AgentContext, AgentResult, WorkoutAdvice


class WorkoutAgent(BaseAgent):
    name = "workout_agent"
    description = "负责运动计划和训练建议"

    def run(self, task: str, context: AgentContext) -> AgentResult:
        profile = context.user_profile
        packet = context.context_packet or {}
        packet_profile = packet.get("profile", {})
        safety_constraints = packet.get("safety_constraints", [])
        recent_logs_summary = packet.get("recent_logs_summary", {})
        progress = packet.get("progress", {})

        user_goal = packet_profile.get("goal") or profile.goal or "未设置健身目标"
        warnings = []

        # 1、确定每周建议训练天数
        if packet_profile.get("weekly_workout_days") is not None:
            rec_days = packet_profile["weekly_workout_days"]
        elif profile.weekly_workout_days is not None:
            rec_days = profile.weekly_workout_days
        else:
            rec_days = 3

        # 2、根据 activity_level 判断训练强度
        activity = packet_profile.get("activity_level") or profile.activity_level
        if activity == "beginner":
            intensity = "低到中等强度"
        elif activity == "intermediate":
            intensity = "中等强度"
        elif activity == "advanced":
            intensity = "中高强度"
        else:
            intensity = "低到中等强度"

        # 3、有伤病则添加警告
        injuries = packet_profile.get("injuries", profile.injuries)
        if injuries and len(injuries) > 0:
            warnings.append("检测到伤病限制，训练前建议咨询专业人士，并避免诱发疼痛的动作")
        warnings.extend(safety_constraints)

        # 4、简单默认运动类型与周计划（固定模板，后续可扩展）
        workout_types = ["有氧", "力量训练"]
        weekly_plan = [
            "周一：全身力量训练",
            "周三：有氧+核心训练",
            "周五：间歇有氧+拉伸放松"
        ]

        # 5、组装 WorkoutAdvice 对象
        advice = WorkoutAdvice(
            summary=(
                f"已收到运动规划请求：{task}，用户健身目标：{user_goal}。"
                f"最近7天运动摘要：{recent_logs_summary}。"
                f"最新进度：{progress.get('summary') if isinstance(progress, dict) else '暂无'}。"
            ),
            recommended_days_per_week=rec_days,
            workout_types=workout_types,
            intensity=intensity,
            weekly_plan=weekly_plan,
            warnings=warnings
        )

        try:
            context.memory["last_workout_advice"] = advice.model_dump()
        except AttributeError:
            context.memory["last_workout_advice"] = advice.dict()

        # 6、封装返回结果
        return AgentResult(
            agent_name=self.name,
            success=True,
            message=advice.summary,
            data={
                "advice": advice.model_dump()
            },
            request_id=context.request_id,
        )
