import re

from pydantic import BaseModel

from app.core.schemas import DailyLog
from app.tools.base import BaseTool


class CheckInParserInput(BaseModel):
    text: str
    date: str


class CheckInParserOutput(DailyLog):
    pass


def parse_daily_log(text: str, date: str) -> DailyLog:
    weight_match = re.search(
        r"(?:体重)?\s*(\d{2,3}(?:\.\d+)?)\s*(?:kg|公斤|千克)",
        text,
        re.IGNORECASE
    )

    weight_kg = float(weight_match.group(1)) if weight_match else None

    segments = re.split(r"[，。；,\n]", text)

    meal_keywords = ("早餐", "午餐", "晚餐", "加餐")
    meals = [
        segment.strip()
        for segment in segments
        if any(keyword in segment for keyword in meal_keywords)
    ]

    workout_keywords = ("运动", "训练", "跑步", "健身", "走路", "散步")

    workout_segments = [
        segment.strip()
        for segment in segments
        if any(keyword in segment for keyword in workout_keywords)
    ]

    workout = "；".join(workout_segments) if workout_segments else None

    return DailyLog(
        date=date,
        weight_kg=weight_kg,
        meals=meals,
        workout=workout,
        note=text
    )




# 新增工具封装类
class CheckInParserTool(BaseTool):
    name = "checkin_parser_tool"
    description = "从每日打卡文本中提取体重、饮食和运动记录"
    input_model = CheckInParserInput
    output_model = CheckInParserOutput
    risk_level = "low"
    allowed_agents = {"checkin_agent"}
    idempotent = True

    def execute(self, **kwargs) -> dict:
        daily_log = parse_daily_log(
            text=kwargs["text"],
            date=kwargs["date"]
        )
        return daily_log.model_dump()
