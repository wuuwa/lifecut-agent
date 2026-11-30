"""Exact local commands for common records when a model is unavailable."""
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from unicodedata import normalize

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


CHINESE_DATE = r"(?:(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*)?(\d{1,2})\s*[日号]"
DATE_WORD = (r"\d{4}-\d{2}-\d{2}|(?:(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*)?\d{1,2}\s*[日号]"
             r"|大前天|前天|昨天|今天|明天|后天")
DATE_MOVE = re.compile(
    rf"(?P<source>[^。！？?!；;\n]*?)(?:移到|移至|挪到|挪至|转到|移记到|换到|放到|改到|改成|改为|更正为|应该是|实际是|应为|[，,]是)"
    rf"\s*(?P<destination>{DATE_WORD})(?:的)?\s*(?P<meal>{'|'.join(MEAL_NAMES)})?[。！! ]*$")
EXPLICIT_MEAL = re.compile(
    rf"(?:请|请帮我|帮我)?\s*(?:把|将)?\s*(?P<date>{DATE_WORD})(?:的|记的)?\s*"
    rf"(?P<meal>{'|'.join(MEAL_NAMES)})(?:的?记录)?"
    r"(?:的?日期(?:记错了|错了)?|记错日期了|记错了|记到错的日期了)?[，, ]*$")


def named_date(value, today):
    if chinese := re.fullmatch(CHINESE_DATE, value):
        try:
            return date(int(chinese[1] or today.year), int(chinese[2] or today.month), int(chinese[3]))
        except ValueError:
            return None
    return date_phrase(value, today)


def meal_date_move(text):
    if re.search(r"如果|怎么|如何|可不可以|能不能|想|能否|是否|[？?]", text):
        return None
    return DATE_MOVE.fullmatch(text.strip())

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


# Meal copying has its own intent so a temporary exclusion never reaches profile tools.
COPY_ACTION = r"照搬|照抄|复制|拷贝"
COPY_MEAL_NAMES = {**MEAL_NAMES, "早上": "breakfast", "中午": "lunch", "晚上": "dinner"}
MEAL_WORD = "|".join(COPY_MEAL_NAMES)
COPY_DESTINATION = re.compile(
    rf"(?:复制到|照搬到|拷贝到|记到|补到|算到|目标(?:日期)?(?:是|为)?|到|至|作为|当作)\s*(?P<date>{DATE_WORD})"
    rf"(?:的|那天的)?\s*(?P<meal>{MEAL_WORD})?")
COPY_SAME_AS = re.compile(r"(?:和|跟|与)(.+?)(?:吃的)?(?:一样|相同)(?:的)?(?=[\s,、。!?;]|$)")
COPY_NEGATED = re.compile(r"(?:不(?:要|用|想)?|别|取消|无需)\s*$")
COPY_CANCEL = re.compile(r"(?:取消|停止|算了|不用了|(?:不用|不|别)(?:照搬|复制)了?)[\s!。,]*")
COPY_EXCLUDE = r"不吃|没(?:有)?吃|不要|不用|别(?:吃|记|加|复制)|不(?:记|加|复制)|去掉|排除|跳过|除了"
COPY_ONLY = r"只(?:要|留|保留|吃|记|复制|照搬)|仅(?:要|保留|吃|记|复制)"
COPY_FILTER = re.compile(rf"(?P<exclude>{COPY_EXCLUDE})|(?P<only>{COPY_ONLY})")
COPY_SUFFIX = re.compile(rf"^(.+?)(?:就|我)?(?:{COPY_EXCLUDE})(?:了)?$")
COPY_ADVICE = re.compile(r"怎么|如何|能不能|可不可以|要不要|建议|长期|以后|从今|每次|帮我分析|吗[?。]?\s*$")


def is_meal_copy(text):
    text = normalize("NFKC", text)
    if COPY_ADVICE.search(text) or not re.search(r"餐|饭|吃|饮食", text):
        return False
    action = re.search(COPY_ACTION, text)
    return bool(not COPY_NEGATED.search(text[:action.start()]) if action else COPY_SAME_AS.search(text))


def is_meal_copy_reply(text):
    text = normalize("NFKC", text)
    if COPY_ADVICE.search(text) or re.search(r"体重|身高|体脂|训练|运动|删除|取消|停止|改成|修改|吗|[?]", text):
        return False
    if COPY_FILTER.search(text) or COPY_DESTINATION.search(text):
        return True
    # Standalone dates and meal labels can continue a just-issued clarification.
    remaining = re.sub(
        rf"{DATE_WORD}|{MEAL_WORD}|来源日期|原日期|来源|原餐次|餐次|是的|确认|那天|这顿|那顿|这餐|那餐|就用"
        r"|的|是|对|就|选|只|[\s,、。!:]", "", text)
    return not remaining and bool(re.search(rf"{DATE_WORD}|{MEAL_WORD}", text))


@dataclass
class MealCopyIntent:
    source_date: date | None = None
    source_meal: str | None = None
    destination_date: date | None = None
    destination_meal: str | None = None
    only: list[str] = field(default_factory=list)
    exclusions: list[str] = field(default_factory=list)
    invalid_date: bool = False


def meal_copy_intent(messages):
    index = next((i for i, msg in enumerate(messages) if is_meal_copy(msg.text)), None)
    if index is None:
        return None
    intent = MealCopyIntent(destination_date=messages[index].local_date)
    for msg in messages[index:]:
        text = normalize("NFKC", msg.text)
        core = []
        selections = {True: [], False: []}
        for clause in re.split(rf"[,。;!?\n]|、(?={COPY_EXCLUDE}|{COPY_ONLY})", text):
            clause = clause.strip()
            suffix = COPY_SUFFIX.fullmatch(clause)
            filt = COPY_FILTER.search(clause)
            if suffix and (not filt or filt.start() >= len(suffix[1])):
                tail = suffix[1].strip()
                if re.fullmatch(MEAL_WORD, tail):
                    continue
                exclude = True
                prefix = ""
            elif filt:
                tail = clause[filt.end():]
                prefix = clause[:filt.start()]
                exclude = bool(filt["exclude"])
                if re.fullmatch(MEAL_WORD, tail.strip()) or (
                        not exclude and re.search(COPY_ACTION, filt[0]) and re.search(DATE_WORD, tail)):
                    if not exclude:
                        core.append(clause)
                    continue
            else:
                core.append(clause)
                continue
            core.append(prefix)
            tail = re.sub(r"(?:了|之外|以外|这(?:一)?项|这一条|那(?:一)?项)+$", "", tail.strip())
            names = [part.strip(' "“”‘’') for part in re.split(r"、|以及|(?<=.)和(?=.)", tail.removeprefix("了"))]
            selections[exclude].extend(names)
        if selections[True]:
            intent.exclusions = selections[True]
        if selections[False]:
            intent.only = selections[False]
        primary = " ".join(core)
        target = COPY_DESTINATION.search(primary)
        if target:
            destination = named_date(target["date"], msg.local_date)
            intent.destination_date = destination
            intent.destination_meal = COPY_MEAL_NAMES.get(target["meal"], intent.destination_meal)
            primary = primary[:target.start()] + " " + primary[target.end():]
        elif same_as := COPY_SAME_AS.search(primary):
            head, primary = primary[:same_as.start()], same_as[1]
            target_day = re.search(DATE_WORD, head)
            target_meal = re.search(MEAL_WORD, head)
            if target_day:
                intent.destination_date = named_date(target_day[0], msg.local_date)
            if target_meal:
                intent.destination_meal = COPY_MEAL_NAMES[target_meal[0]]
        elif action := re.search(COPY_ACTION, primary):
            head, tail = primary[:action.start()], primary[action.end():]
            head_day, tail_day = re.search(DATE_WORD, head), re.search(DATE_WORD, tail)
            if head_day and tail_day:
                intent.destination_date = named_date(head_day[0], msg.local_date)
                if target_meal := re.search(MEAL_WORD, head):
                    intent.destination_meal = COPY_MEAL_NAMES[target_meal[0]]
                primary = tail
        source_day = list(re.finditer(DATE_WORD, primary))
        if len(source_day) == 1:
            intent.source_date = named_date(source_day[0][0], msg.local_date)
            intent.invalid_date = intent.source_date is None
        elif len(source_day) > 1:
            intent.invalid_date = True
        meals = {COPY_MEAL_NAMES[name] for name in re.findall(MEAL_WORD, primary)}
        if len(meals) == 1:
            intent.source_meal = meals.pop()
        elif meals:
            intent.source_meal = None
    return intent


def select_copy_items(rows, intent):
    def resolve(terms):
        ids = set()
        for term in terms:
            exact = [r for r in rows if term.casefold() == r.data["food"].casefold()]
            matches = exact or [r for r in rows if term and term.casefold() in r.data["food"].casefold()]
            if not matches or len({r.data["food"].casefold() for r in matches}) > 1:
                return None
            ids.update(r.id for r in matches)
        return ids

    only, excluded = resolve(intent.only), resolve(intent.exclusions)
    if only is None or excluded is None:
        return None
    return [row for row in rows if (not intent.only or row.id in only) and row.id not in excluded]
