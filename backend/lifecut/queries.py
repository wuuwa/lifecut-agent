from collections import Counter
from datetime import date, timedelta

from .core import Problem, digest, local_time
from .repository import ref, select_resources, singleton, snapshot

METRICS = {"height": "身高", "weight": "体重", "bmi": "BMI", "body_fat": "体脂率", "waist": "腰围",
           "chest": "胸围", "hips": "臀围", "arm": "臂围", "leg": "腿围"}
UNITS = {**dict.fromkeys(METRICS, "cm"), "weight": "kg", "body_fat": "%", "bmi": "kg/m²"}
NUTRIENTS = ("kcal", "protein", "carbs", "fat")
MEALS = ("breakfast", "lunch", "dinner", "snack", "unclassified")


def metric_rows(db, owner, metric, side="unspecified", start=None, end=None):
    return sorted((r for r in select_resources(db, owner, "measurement", start, end)
                   if r.data["metric"] == metric and r.data["side"] == side),
                  key=lambda r: (r.local_date, r.data["measured_at"] or r.created_at.isoformat(),
                                 r.created_at, r.id), reverse=True)


def metric_data(db, owner, metric, side="unspecified", start=None, end=None):
    if metric not in METRICS or side not in {"left", "right", "unspecified"}:
        raise Problem("VALIDATION_ERROR", "未知指标或侧别")
    source = "weight" if metric == "bmi" else metric
    rows = metric_rows(db, owner, source, side, start, end)
    all_rows = rows if start is None and end is None else metric_rows(db, owner, source, side)
    history = [snapshot(r) for r in rows]
    current = snapshot(all_rows[0]) if all_rows else None
    note = None
    if metric == "bmi":
        heights = metric_rows(db, owner, "height")
        note = "按当前身高计算"
        height = heights[0] if heights else None

        def convert(item):
            return ({**item, "value": round(item["value"] / (height.data["value"] / 100) ** 2, 1),
                     "unit": UNITS["bmi"], "source": "计算值", "height_source": snapshot(height)}
                    if item and height else None)

        history = [convert(item) for item in history] if height else []
        current = convert(current)
    daily = {}
    for item in history:
        daily.setdefault(item["local_date"], item)
    trend = list(reversed(daily.values()))
    return {"metric": metric, "side": side, "label": METRICS[metric], "unit": UNITS[metric],
            "current": current, "records": history, "trend": trend,
            "change": round(trend[-1]["value"] - trend[0]["value"], 2) if len(trend) > 1 else None,
            "note": note}


def metric_summary(db, owner):
    latest = {}
    for row in select_resources(db, owner, "measurement"):
        key = (row.data["metric"], row.data["side"])
        previous = latest.get(key)
        order = lambda item: (item.local_date, item.data["measured_at"] or item.created_at.isoformat(), item.created_at)
        if previous is None or order(row) > order(previous):
            latest[key] = row
    current = {name: {side: snapshot(row) for (key, side), row in latest.items() if key == name}
               for name in METRICS}
    height, weight = current["height"].get("unspecified"), current["weight"].get("unspecified")
    if height and weight:
        current["bmi"]["unspecified"] = {
            **weight, "value": round(weight["value"] / (height["value"] / 100) ** 2, 1),
            "unit": UNITS["bmi"], "source": "计算值", "height_source": height}
    return current


def plan_data(db, owner, kind, day):
    if kind not in {"nutrition", "workout"}:
        raise Problem("VALIDATION_ERROR", "未知方案类型")
    schedule = singleton(db, owner, "schedule", kind)
    entries = schedule.data["entries"] if schedule else []
    valid = [entry for entry in entries if not entry.get("cancelled")]
    current = next((e for e in valid if e["start"] <= day.isoformat() and
                    (not e["end"] or e["end"] > day.isoformat())), None)
    plans = {r.id: snapshot(r) for r in select_resources(db, owner, kind + "_version")}
    return {"kind": kind, "schedule_version": schedule.version if schedule else 0,
            "current": {**current, "plan": plans[current["id"]]} if current else None,
            "future": [{**e, "plan": plans[e["id"]]} for e in valid if e["start"] > day.isoformat()],
            "history": [{**e, "plan": plans[e["id"]]} for e in entries]}


def food_totals(rows):
    missing = [row for row in rows if any((row.data.get("nutrition") or {}).get(k) is None for k in NUTRIENTS)]
    total = {k: sum((row.data.get("nutrition") or {}).get(k) or 0 for row in rows
                    if (row.data.get("nutrition") or {}).get(k) is not None)
             if any((row.data.get("nutrition") or {}).get(k) is not None for row in rows) else None
             for k in NUTRIENTS}
    return {"item_count": len(rows), "missing_count": len(missing), "totals": total,
            "estimated": any(r.data.get("nutrition_source") == "model_estimate" for r in rows)}


def meal_day_window(day):
    return day, day + timedelta(days=1)


def meal_data(db, owner, start, end):
    rows = select_resources(db, owner, "meal_item", start, end)
    groups = select_resources(db, owner, "meal", start, end)
    days = []
    nutrition = plan_data(db, owner, "nutrition", start)
    for offset in range((end - start).days):
        day = start + timedelta(days=offset)
        day_rows = [r for r in rows if r.local_date == day]
        meals = []
        for meal in MEALS:
            items = [r for r in day_rows if r.data["meal_type"] == meal]
            group = next((g for g in groups if g.local_date == day and g.data["meal_type"] == meal), None)
            if items or (group and group.data.get("status") == "skipped"):
                meals.append({"meal_type": meal, "status": group.data.get("status") if group else "unmarked",
                              "id": group.id if group else None, "version": group.version if group else None,
                              "items": [snapshot(r) for r in items],
                              **food_totals(items)})
        target = next((e for e in nutrition["history"] if not e.get("cancelled") and
                       e["start"] <= day.isoformat() and (not e["end"] or e["end"] > day.isoformat())), None)
        stats = food_totals(day_rows)
        delta = {k: stats["totals"][k] - target["plan"]["content"][k] for k in NUTRIENTS} if (
            target and day_rows and not stats["missing_count"]) else None
        days.append({"local_date": day.isoformat(), "meals": meals, "target": target,
                     "recorded_delta": delta, **stats})
    return days


def effective_memory(db, owner, day, *, all_states=False):
    today = day.isoformat()
    result = []
    for row in select_resources(db, owner, "memory", include_deleted=all_states):
        item = snapshot(row)
        active = (not row.deleted_at and item["state"] == "effective" and
                  (not item.get("valid_from") or item["valid_from"] <= today) and
                  (not item.get("valid_to") or today < item["valid_to"]))
        if all_states or active:
            result.append({**item, "active": active})
    return result


def profile_data(db, owner, day):
    row = singleton(db, owner, "profile", "main")
    data = snapshot(row) if row else {}
    for fact in reversed(effective_memory(db, owner, day)):
        if fact.get("field") and fact.get("valid_to"):
            data[fact["field"]] = fact["value"]
    return data


def reminders(db, account):
    at = local_time(account)
    monday = at.date() - timedelta(days=at.weekday())
    if at.weekday() == 0 and at.hour < 9:
        monday -= timedelta(days=7)
    start = monday - timedelta(days=7)
    row = singleton(db, account.id, "reminder", start.isoformat())
    if row and row.data.get("state") in {"dismissed", "handled"}:
        return []
    return [{"id": row.id if row else None, "version": row.version if row else None,
             "start": start.isoformat(), "end": monday.isoformat()}]


def review_snapshot(db, owner, start, end):
    if start >= end or (end - start).days > 90:
        raise Problem("VALIDATION_ERROR", "请选择长度为 1 至 90 天的复盘范围")
    measures = select_resources(db, owner, "measurement", start, end)
    workouts = select_resources(db, owner, "workout_session", start, end)
    foods = select_resources(db, owner, "meal_item", start, end)
    meal_rows = select_resources(db, owner, "meal", start, end)
    days = meal_data(db, owner, start, end)
    recorded = [row for row in days if row["item_count"]]
    complete = [row for row in recorded if not row["missing_count"]]
    planned = [r for r in workouts if r.data.get("plan_id") and r.data["schedule_state"] != "replaced"]
    distribution = dict(Counter((r.data.get("log") or {}).get("status", "unlogged") for r in planned))
    targets = {d["local_date"]: d["target"]["id"] for d in days if d["target"]}
    height = metric_rows(db, owner, "height")
    refs = [ref(r) for r in measures + workouts + foods + meal_rows + height[:1]]
    body = {}
    for metric in METRICS:
        if metric == "bmi":
            continue
        for side in ("unspecified", "left", "right") if metric in {"arm", "leg"} else ("unspecified",):
            daily = {}
            subset = sorted((r for r in measures if r.data["metric"] == metric and r.data["side"] == side),
                            key=lambda r: (r.local_date, r.data["measured_at"] or r.created_at.isoformat(), r.created_at))
            for r in subset:
                daily[r.local_date] = r
            points = list(daily.values())
            if points:
                body[metric if side == "unspecified" else f"{metric}_{side}"] = {
                    "count": len(subset), "dates": len(points), "first": snapshot(points[0]), "last": snapshot(points[-1]),
                    "change": round(points[-1].data["value"] - points[0].data["value"], 2) if len(points) > 1 else None}
    if height and "weight" in body:
        def bmi_at(item):
            return {**item, "value": round(item["value"] / (height[0].data["value"] / 100) ** 2, 1),
                    "unit": UNITS["bmi"]}
        weight = body["weight"]
        first, last = bmi_at(weight["first"]), bmi_at(weight["last"])
        body["bmi"] = {**weight, "first": first, "last": last,
                       "height_version": ref(height[0]),
                       "change": round(last["value"] - first["value"], 1) if weight["dates"] > 1 else None}
    return {"start": start.isoformat(), "end": end.isoformat(), "body": body,
            "intake": {**food_totals(foods), "recorded_days": len(recorded), "complete_days": len(complete),
                       "daily_average": {k: sum(d["totals"][k] for d in complete) / len(complete)
                                         if complete else None for k in NUTRIENTS}},
            "training": {"planned": len(planned), "statuses": distribution,
                         "completion_rate": distribution.get("completed", 0) / len(planned) if planned else None,
                         "unplanned": sum(not r.data.get("plan_id") for r in workouts),
                         "feelings": [r.data["log"]["feeling"] for r in workouts
                                      if (r.data.get("log") or {}).get("feeling")]},
            "refs": refs, "targets": targets, "fingerprint": digest([refs, targets])}


def review_data(db, account):
    rows = select_resources(db, account.id, "review", limit=50)
    fingerprints = {}
    reports = []
    for row in rows:
        key = (row.data["start"], row.data["end"])
        if key not in fingerprints:
            fingerprints[key] = review_snapshot(db, account.id, *(date.fromisoformat(d) for d in key))["fingerprint"]
        reports.append({**snapshot(row), "stale": fingerprints[key] != row.data["fingerprint"] or row.data["stale"]})
    return {"reports": reports, "reminders": reminders(db, account)}
