import re
from collections import defaultdict

from app.core.schemas import AgentTask, IntentPrediction


class IntentClassifier:
    """High-precision, multi-label intent signal for Supervisor routing."""

    VALID_HINTS = {
        "checkin",
        "nutrition",
        "workout",
        "progress",
        "weekly_review",
    }

    _PATTERNS = {
        "weekly_review": {
            1.0: (
                r"周复盘",
                r"本周总结",
                r"下周计划",
                r"每周复盘",
                r"周报",
            ),
        },
        "progress": {
            0.8: (
                r"减脂进度",
                r"体重趋势",
                r"最近.{0,4}(变化|效果)",
                r"进展怎么样",
                r"平台期",
                r"趋势",
            ),
            0.35: (r"进度", r"变化", r"复盘"),
        },
        "checkin": {
            0.9: (
                r"打卡",
                r"帮我记录",
                r"记录一下",
                r"登记一下",
                r"记一笔",
            ),
            0.45: (r"今天.{0,20}(体重|吃了|运动|跑步|训练)",),
        },
        "nutrition": {
            0.65: (
                r"饮食",
                r"热量",
                r"卡路里",
                r"早餐",
                r"午餐",
                r"晚餐",
                r"蛋白质",
                r"碳水",
                r"脂肪",
                r"吃了",
                r"怎么吃",
                r"食谱",
            ),
        },
        "workout": {
            0.65: (
                r"运动",
                r"训练",
                r"跑步",
                r"健身",
                r"力量",
                r"有氧",
                r"深蹲",
                r"散步",
                r"怎么练",
            ),
        },
    }

    def __init__(
        self,
        single_intent_threshold: float = 0.65,
        ambiguity_margin: float = 0.15,
    ):
        self.single_intent_threshold = single_intent_threshold
        self.ambiguity_margin = ambiguity_margin

    def classify(self, task: AgentTask) -> IntentPrediction:
        if task.intent_hint in self.VALID_HINTS:
            return IntentPrediction(
                intents=[task.intent_hint],
                confidence=1.0,
                ambiguous=False,
                evidence=[f"explicit_hint:{task.intent_hint}"],
                source="explicit_hint",
                suggested_hint=task.intent_hint,
                scores={task.intent_hint: 1.0},
            )

        text = self._normalize(task.content)
        raw_scores: dict[str, float] = defaultdict(float)
        evidence: dict[str, list[str]] = defaultdict(list)

        for intent, weighted_patterns in self._PATTERNS.items():
            for weight, patterns in weighted_patterns.items():
                for pattern in patterns:
                    if re.search(pattern, text, flags=re.IGNORECASE):
                        raw_scores[intent] += weight
                        evidence[intent].append(pattern)

        scores = {
            intent: min(1.0, round(score, 3))
            for intent, score in raw_scores.items()
            if score > 0
        }
        matched = [
            intent
            for intent, score in sorted(
                scores.items(),
                key=lambda item: item[1],
                reverse=True,
            )
            if score >= self.single_intent_threshold
        ]

        if not matched:
            return IntentPrediction(
                intents=["unknown"],
                confidence=max(scores.values(), default=0.0),
                ambiguous=True,
                evidence=[
                    f"{intent}:{pattern}"
                    for intent, patterns in evidence.items()
                    for pattern in patterns
                ],
                source="fallback",
                suggested_hint=None,
                scores=scores,
            )

        top_score = scores[matched[0]]
        ambiguous = len(matched) > 1
        if len(matched) == 1 and len(scores) > 1:
            second_score = sorted(scores.values(), reverse=True)[1]
            ambiguous = top_score - second_score < self.ambiguity_margin

        suggested_hint = (
            matched[0]
            if len(matched) == 1 and not ambiguous
            else None
        )
        return IntentPrediction(
            intents=matched,
            confidence=top_score,
            ambiguous=ambiguous,
            evidence=[
                f"{intent}:{pattern}"
                for intent in matched
                for pattern in evidence[intent]
            ],
            source="rules",
            suggested_hint=suggested_hint,
            scores=scores,
        )

    @staticmethod
    def _normalize(text: str) -> str:
        return re.sub(r"\s+", " ", text.strip().lower())
