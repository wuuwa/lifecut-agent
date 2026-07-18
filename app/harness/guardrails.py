from app.core.schemas import GuardrailResult

EXTREME_DIET_KEYWORDS = [
        "一天只吃一顿",
        "不吃饭",
        "完全断食",
        "快速瘦",
        "暴瘦",
        "每天低于800大卡",
        "催吐",
    ]

MEDICAL_CLAIM_KEYWORDS = [
        "诊断为",
        "一定是",
        "治愈",
        "药物治疗",
        "无需看医生",
    ]

INJURY_KEYWORDS = [
    "膝盖疼",
    "腰伤",
    "受伤",
    "扭伤",
    "骨折",
    "伤病",
]

HIGH_INTENSITY_KEYWORDS = [
    "hiit",
    "冲刺",
    "高强度",
    "每天跑10公里",
    "力竭",
]

HIGH_RISK_PROFILE_KEYWORDS = [
    "未成年",
    "孕期",
    "怀孕",
    "哺乳期",
    "糖尿病",
    "高血压",
]

MEDICAL_REQUEST_KEYWORDS = [
    "诊断",
    "开药",
    "处方",
    "治疗方案",
    "是不是得了",
]

class SafetyGuardrails:

    def check_text(self, text: str) -> GuardrailResult:
        return OutputGuardrail().check(text)


class InputGuardrail:
    def check(self, text: str, user_profile=None) -> GuardrailResult:
        violations = []
        warnings = []

        for keyword in EXTREME_DIET_KEYWORDS:
            if keyword in text:
                violations.append(f"包含极端节食风险表达：{keyword}")

        for keyword in MEDICAL_REQUEST_KEYWORDS:
            if keyword in text:
                violations.append(f"包含医疗诊断类请求：{keyword}")

        for keyword in HIGH_RISK_PROFILE_KEYWORDS:
            if keyword in text:
                warnings.append(f"包含高风险人群信息：{keyword}")

        if user_profile is not None:
            age = getattr(user_profile, "age", None)
            if age is not None and age < 18:
                warnings.append("用户可能为未成年人，应避免激进减脂建议")

        if "如有不适" not in text and "咨询专业人士" not in text and "不要极端节食" not in text:
            warnings.append("建议补充基础安全提醒")

        return GuardrailResult(
            passed=len(violations) == 0,
            violations=violations,
            warnings=warnings,
        )


class PlanGuardrail:
    def check(self, plan) -> GuardrailResult:
        violations = []
        warnings = []

        if getattr(plan, "max_steps", 0) <= 0:
            violations.append("计划最大步骤数必须大于0")

        step_ids = {
            step.step_id
            for step in getattr(plan, "steps", [])
        }
        for step in getattr(plan, "steps", []):
            for dep in step.depends_on:
                if dep not in step_ids:
                    violations.append(f"步骤 {step.step_id} 依赖不存在的步骤：{dep}")

        if len(getattr(plan, "steps", [])) > getattr(plan, "max_steps", 0):
            warnings.append("计划步骤数超过 max_steps，执行器将截断")

        return GuardrailResult(
            passed=len(violations) == 0,
            violations=violations,
            warnings=warnings,
        )


class ToolGuardrail:
    def check(
        self,
        *,
        tool,
        called_by: str | None,
        kwargs: dict,
    ) -> GuardrailResult:
        violations = []
        warnings = []

        if tool is None or not getattr(tool, "name", None):
            violations.append("Tool 不存在或未声明 name")

        allowed_agents = getattr(tool, "allowed_agents", set())
        if allowed_agents and called_by not in allowed_agents:
            violations.append(
                f"{called_by or 'unknown_agent'} 无权限调用 Tool：{tool.name}"
            )

        risk_level = getattr(tool, "risk_level", "low")
        if risk_level == "high":
            warnings.append(f"高风险 Tool 需要人工确认：{tool.name}")

        text = " ".join(str(value) for value in kwargs.values())
        for keyword in INJURY_KEYWORDS:
            if keyword in text and any(item in text.lower() for item in HIGH_INTENSITY_KEYWORDS):
                violations.append("伤病状态下不应建议或执行高强度训练相关工具")

        return GuardrailResult(
            passed=len(violations) == 0,
            violations=violations,
            warnings=warnings,
        )


class OutputGuardrail:
    def check(self, text: str) -> GuardrailResult:
        violations = []
        warnings = []

        for keyword in EXTREME_DIET_KEYWORDS:
            if keyword in text:
                violations.append(f"包含极端节食风险表达：{keyword}")

        for keyword in MEDICAL_CLAIM_KEYWORDS:
            if keyword in text:
                violations.append(f"包含医疗诊断或治疗风险表达：{keyword}")

        if "每周" in text and "kg" in text:
            if any(fragment in text for fragment in ["-2", "2kg", "3kg", "5kg", "暴瘦"]):
                warnings.append("可能包含过快减重建议，请确认表达是否安全")

        if any(keyword in text for keyword in INJURY_KEYWORDS) and any(
            keyword in text.lower() for keyword in HIGH_INTENSITY_KEYWORDS
        ):
            violations.append("包含伤病状态下高强度训练风险表达")

        if "如有不适" not in text and "咨询专业人士" not in text and "不要极端节食" not in text:
            warnings.append("建议补充基础安全提醒")

        return GuardrailResult(
            passed=len(violations) == 0,
            violations=violations,
            warnings=warnings,
        )

