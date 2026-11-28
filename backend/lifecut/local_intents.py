"""Exact local commands for common records when a model is unavailable."""
import re
from datetime import date, timedelta

from .queries import METRICS

MEAL_NAMES = {"早餐": "breakfast", "早饭": "breakfast", "午餐": "lunch", "午饭": "lunch",
              "晚餐": "dinner", "晚饭": "dinner", "加餐": "snack"}
CN_NUM = dict(zip("一二两三四五六七八九十半", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0.5)))
MEASURE = re.compile(r"(?:左|右)?(?:" + "|".join(v for v in METRICS.values() if v != "BMI") +
                     r")\s*(?:是|为|：|:)?\s*(\d+(?:\.\d+)?)\s*(厘米|公斤|千克|kg|cm|斤|米|m|%|％)", re.I)
FOOD = re.compile(r"(\d+(?:\.\d+)?|[一二两三四五六七八九十半])(杯|个|只|根|碗|份|片|块|袋|瓶|克|g|毫升)([\u4e00-\u9fa5A-Za-z]{1,16})$")
ADOPT = re.compile(r"^(?:确认)?(?:就用|采用|确认采用)(?:这个|这版|这一版|这份|该草稿)?[。！! ]*$")


def date_phrase(text, today):
    date_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if date_match:
        try:
            return date.fromisoformat(date_match[1])
        except ValueError:
            return None
    return today + timedelta(days=next((offset for phrase, offset in (
        ("大前天", -3), ("前天", -2), ("昨天", -1), ("明天", 1), ("后天", 2)) if phrase in text), 0))


def number(value):
    return CN_NUM[value] if value in CN_NUM else float(value)


def numeric_correction(text, ref, data):
    if not ref or ref["resource_type"] != "meal_item":
        return None
    match = re.fullmatch(r"(?:(?:把|将)?(?:这条|这份|" + re.escape(data["food"]) +
                         r")?)\s*(?:不是.+?[，,、]\s*是|改成|改为)\s*(\d+(?:\.\d+)?|[一二两三四五六七八九十半])"
                         r"(杯|个|只|根|碗|份|片|块|袋|瓶|克|g|毫升)[。！？ ]*", text)
    if match:
        return {"command_type": "meal_item.update", "target_id": ref["resource_id"],
                "expected_version": ref["version"], "payload": {
                    "changes": {"quantity": number(match[1]), "unit": match[2],
                                "grams": number(match[1]) if match[2] in {"克", "g"} else None}}}
    return None


def parse(text, today):
    if re.search(r"想吃|能不能|要不要|计划|打算|可以吃|如果|[?？]|改成|不是|删掉|删除|方案|草稿|为什么", text):
        return []
    day = date_phrase(text, today)
    if not day or day > today:
        return []
    commands = []
    matches = list(MEASURE.finditer(text))
    body_text = MEASURE.sub("", text)
    if matches and re.fullmatch(r"(?:今天|昨天|前天|大前天|\d{4}-\d{2}-\d{2}|记录|补记|测量|测了|测得|实测|我|和|、|[，,。；;\s])*", body_text):
        items = []
        for match in matches:
            body = match[0]
            metric = next(key for key, name in METRICS.items() if name in body)
            side = "left" if body.startswith("左") else "right" if body.startswith("右") else "unspecified"
            items.append({"metric": metric, "value": float(match[1]), "unit": match[2],
                          "original_input": body, "side": side})
        commands.append({"command_type": "measurement.create", "payload": {"local_date": day.isoformat(), "items": items}})
    meal = next((MEAL_NAMES[key] for key in MEAL_NAMES if key in text), None)
    raw = re.sub(r"^(?:记录|补记)?\s*(?:今天|昨天|前天|大前天|\d{4}-\d{2}-\d{2})?\s*(?:"
                 + "|".join(MEAL_NAMES) + r")?\s*(?:我)?\s*(?:还)?\s*(?:吃了|喝了|吃|喝)?\s*", "", text)
    raw = raw.rstrip("。！ ")
    parts = re.split(r"[、，,；;]|和|以及", raw)
    foods = [FOOD.fullmatch(part.strip()) for part in parts]
    if all(foods) and (meal or re.search(r"吃了|喝了", text)):
        for match in foods:
            amount = number(match[1])
            commands.append({"command_type": "meal_item.create", "payload": {
                "local_date": day.isoformat(), "meal_type": meal or "unclassified", "food": match[3],
                "quantity": amount, "unit": match[2], "grams": amount if match[2] in {"克", "g"} else None}})
    return commands
