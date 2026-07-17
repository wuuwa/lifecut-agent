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

class SafetyGuardrails:

    def check_text(self, text: str) -> GuardrailResult:
        violations = []
        warnings = []

        for keyword in EXTREME_DIET_KEYWORDS:
            if keyword in text:
                violations.append(f"包含极端节食风险表达：{keyword}")

        for keyword in MEDICAL_CLAIM_KEYWORDS:
            if keyword in text:
                violations.append(f"包含医疗诊断或治疗风险表达：{keyword}")

        if "如有不适" not in text and "咨询专业人士" not in text and "不要极端节食" not in text:
            warnings.append("建议补充基础安全提醒")

        return GuardrailResult(
            passed=len(violations) == 0,
            violations=violations,
            warnings=warnings,
        )

