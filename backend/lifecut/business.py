import re
from datetime import UTC, date, timedelta
from math import isclose
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from .contracts import Command, PAYLOADS, WorkoutPlan
from .core import Problem, digest, local_time, now, uid
from .models import Action
from .queries import NUTRIENTS, UNITS, effective_memory, meal_day_window, metric_rows, plan_data, profile_data, review_snapshot
from .repository import (event, get_resource, lookup_action, new_resource, owned, ref, select_resources,
                         singleton, snapshot, update, version_check)


INTERNAL = {"meal_item.set_estimate", "meal_item.estimate_failed", "review.save", "meal.copy"}
CONFIRMATION = {"draft.adopt", "memory.confirm", "record.delete", "meal.delete", "operation.undo", "memory.delete"}
REVERSIBLE = {"measurement.create", "measurement.update", "meal_item.create", "meal_item.update",
              "record.delete", "profile.patch", "memory.propose", "memory.confirm", "memory.patch",
              "memory.delete", "workout_session.create", "workout_log.upsert", "meal.status.set", "meal.delete", "meal.move", "meal.copy"}


class Business:
    def __init__(self, db, account, *, day=None, run=None, source=None):
        self.db, self.account, self.owner = db, account, account.id
        self.day = day or local_time(account).date()
        self.today = local_time(account).date()
        self.run, self.source = run, source or {"type": "button"}
        self.changes = []
        self.result = {}

    def create(self, kind, data, day=None, key=None, *, audit=True):
        row = new_resource(self.db, self.owner, kind, data, day, key)
        if audit:
            self.changes.append({"before": None, "after": snapshot(row)})
        return row

    def change(self, row, data=None, **kwargs):
        before = snapshot(row)
        update(row, data, **kwargs)
        self.changes.append({"before": before, "after": snapshot(row)})
        return row

    def target(self, kind, cmd, *, check=True):
        row = get_resource(self.db, self.owner, kind, cmd.target_id)
        if check:
            version_check(row, cmd.expected_version)
        return row

    def date(self, value):
        result = value or self.day
        if result > self.today or result.year < 1900:
            raise Problem("VALIDATION_ERROR", "请确认实际发生日期，不能保存未来记录")
        return result

    def date_time(self, measured_at, day, precision):
        if measured_at and measured_at.utcoffset() is None:
            raise Problem("VALIDATION_ERROR", "精确时间需要时区偏移")
        if measured_at:
            actual_day = local_time(self.account, measured_at).date()
            if day and day != actual_day:
                raise Problem("VALIDATION_ERROR", "本地日期与精确时间不一致")
            day = actual_day
        if precision == "time" and not measured_at:
            raise Problem("VALIDATION_ERROR", "请提供精确时间")
        if precision == "date" and measured_at:
            raise Problem("VALIDATION_ERROR", "提供精确时间时请选择时间精度")
        if measured_at and measured_at > now():
            raise Problem("VALIDATION_ERROR", "测量时间不能在未来")
        return self.date(day), measured_at.astimezone(UTC).isoformat() if measured_at else None

    def measurement_values(self, metric, value, unit, side, exclude_id=None):
        normalized = unit.lower().strip()
        if metric == "weight":
            units = {"kg": 1, "公斤": 1, "千克": 1, "斤": 0.5}
        elif metric == "body_fat":
            units = {"%": 1, "％": 1}
        else:
            units = {"cm": 1, "厘米": 1, "m": 100, "米": 100}
        if normalized not in units or (side != "unspecified" and metric not in {"arm", "leg"}):
            raise Problem("VALIDATION_ERROR", "请检查指标单位或侧别")
        standard = value * units[normalized]
        if metric == "body_fat" and standard >= 100:
            raise Problem("VALIDATION_ERROR", "体脂率须大于 0 且小于 100")
        bounds = {"height": (40, 260), "weight": (10, 650)}
        low, high = bounds.get(metric, (1, 350))
        previous = next((r for r in metric_rows(self.db, self.owner, metric, side) if r.id != exclude_id), None)
        if standard < low or standard > high or (previous and metric != "body_fat" and
                                                  not 0.5 <= standard / previous.data["value"] <= 2):
            raise Problem("AMBIGUOUS_TARGET", f"识别到 {standard:g} {UNITS[metric]}，请核对单位或测量值")
        return {"value": standard, "unit": UNITS[metric], "original_value": value, "original_unit": unit}

    def measurement_create(self, cmd, payload):
        day, at = self.date_time(payload.measured_at, payload.local_date, payload.precision)
        batch = self.create("measurement_batch", {"precision": payload.precision, "measured_at": at,
                                                   "source": self.source}, day, audit=False)
        for item in payload.items:
            values = self.measurement_values(item.metric, item.value, item.unit, item.side)
            if item.metric == "height":
                heights = metric_rows(self.db, self.owner, "height")
                if heights and isclose(values["value"], heights[0].data["value"]):
                    current = heights[0]
                    raise Problem("HEIGHT_ALREADY_RECORDED",
                                  f"已有 {current.data['value']:g} cm 的身高记录（{current.local_date}）", 409)
            self.create("measurement", {**item.model_dump(mode="json"), **values, "batch_id": batch.id,
                                        "precision": payload.precision, "measured_at": at,
                                        "source_reference": self.source}, day)

    def measurement_update(self, cmd, payload):
        row = self.target("measurement", cmd)
        data = dict(row.data)
        if payload.value is not None or payload.unit is not None:
            value = data["original_value"] if payload.value is None else payload.value
            data.update(self.measurement_values(data["metric"], value, payload.unit or data["original_unit"],
                                                data["side"], row.id))
        if payload.original_input:
            data["original_input"] = payload.original_input
        day = row.local_date
        if payload.measured_at or payload.local_date or payload.precision:
            precision = payload.precision or ("time" if payload.measured_at else "date")
            day, at = self.date_time(payload.measured_at, payload.local_date, precision)
            data.update(precision=precision, measured_at=at)
        self.change(row, data, day=day)

    def meal_group(self, day, meal, *, allow_skipped=False):
        key = f"{day}:{meal}"
        row = singleton(self.db, self.owner, "meal", key)
        if row and row.data["status"] == "skipped" and not allow_skipped:
            raise Problem("AMBIGUOUS_TARGET", "该餐标记为未吃，请先解除未吃状态")
        return row or self.create("meal", {"meal_type": meal, "status": "unmarked"}, day, key, audit=False)

    def meal_status_set(self, cmd, payload):
        day = self.date(payload.local_date)
        row = self.meal_group(day, payload.meal_type, allow_skipped=True)
        if cmd.expected_version is not None:
            version_check(row, cmd.expected_version)
        elif row.version != 1 or row.data["status"] != "unmarked":
            version_check(row, cmd.expected_version)
        items = select_resources(self.db, self.owner, "meal_item", day, day + timedelta(days=1))
        if payload.status == "skipped" and any(i.data["meal_id"] == row.id for i in items):
            raise Problem("AMBIGUOUS_TARGET", "该餐已有食物，请先处理对应记录")
        self.change(row, {**row.data, "status": payload.status})

    def meal_items(self, meal):
        return [row for row in select_resources(self.db, self.owner, "meal_item", *meal_day_window(meal.local_date))
                if row.data["meal_id"] == meal.id]

    def confirmed_meal_items(self, meal, items):
        rows = self.meal_items(meal)
        current = {row.id: row.version for row in rows}
        confirmed = {str(item.id): item.version for item in items}
        if current != confirmed or len(confirmed) != len(items):
            raise Problem("VERSION_CONFLICT", "餐次项目已有变化，请核对当前项目后确认", 409,
                          {"current": [snapshot(row) for row in rows]})
        return rows

    def meal_delete(self, cmd, payload):
        meal = self.target("meal", cmd)
        for row in self.confirmed_meal_items(meal, payload.items):
            self.change(row, deleted=True)

    def meal_move(self, cmd, payload):
        meal = self.target("meal", cmd)
        day = self.date(payload.local_date)
        if day == meal.local_date:
            raise Problem("VALIDATION_ERROR", "请选择不同的目标日期")
        rows = self.confirmed_meal_items(meal, payload.items)
        destination = self.meal_group(day, meal.data["meal_type"])
        for row in rows:
            self.change(row, {**row.data, "meal_id": destination.id}, day=day)
        self.result = {"from_date": meal.local_date.isoformat(), "to_date": day.isoformat(),
                       "meal_type": meal.data["meal_type"]}

    def meal_copy(self, cmd, payload):
        source = self.target("meal", cmd)
        day = self.date(payload.local_date)
        if day == source.local_date and payload.meal_type == source.data["meal_type"]:
            raise Problem("VALIDATION_ERROR", "请选择另一日期或餐次作为复制目标")
        rows = {row.id: row for row in self.meal_items(source)}
        selected = {str(item.id): item.version for item in payload.items}
        if len(selected) != len(payload.items) or not selected.keys() <= rows.keys():
            raise Problem("VERSION_CONFLICT", "原餐次项目已有变化，请重新选择", 409)
        destination = self.meal_group(day, payload.meal_type)
        copied = {row.data.get("copied_from_item_id") for row in self.meal_items(destination)}
        for item_id, version in selected.items():
            if item_id in copied:
                continue
            row = rows[item_id]
            version_check(row, version)
            self.create("meal_item", {**row.data, "meal_id": destination.id, "meal_type": payload.meal_type,
                                      "source_reference": self.source, "copied_from_item_id": row.id}, day)
        self.result = {"from_date": source.local_date.isoformat(), "to_date": day.isoformat(),
                       "meal_type": payload.meal_type, "already_copied": len(selected.keys() & copied)}

    def food_data(self, data, *, nutrition_changed=False, portion_changed=False):
        if nutrition_changed:
            if not any(value is not None for value in (data["nutrition"] or {}).values()):
                data["nutrition"] = None
            data["nutrition_source"] = "user_provided" if data["nutrition"] else None
            data["assumptions"] = None
        elif portion_changed and data.get("nutrition_source") != "user_provided":
            data.update(nutrition=None, nutrition_source=None, assumptions=None)
        elif portion_changed:
            data["assumptions"] = "份量已变更，保留用户填写的营养数值，请核对。"
        values = data.get("nutrition") or {}
        data["nutrition_state"] = "ready" if all(values.get(k) is not None for k in NUTRIENTS) else "pending"
        return data

    def reuse_nutrition(self, data):
        if data.get("nutrition_source") or not data.get("food"):
            return data
        for row in select_resources(self.db, self.owner, "meal_item", limit=100):
            other = row.data
            if other.get("nutrition_source") != "user_provided" or other["food"].casefold() != data["food"].casefold():
                continue
            if data.get("grams") and other.get("grams"):
                ratio = data["grams"] / other["grams"]
            elif data.get("unit") and data["unit"] == other.get("unit") and data.get("quantity") and other.get("quantity"):
                ratio = data["quantity"] / other["quantity"]
            else:
                continue
            values = other.get("nutrition") or {}
            if any(values.get(k) is None for k in NUTRIENTS):
                continue
            return {**data, "nutrition": {k: values[k] * ratio for k in NUTRIENTS},
                    "nutrition_source": "confirmed_match", "nutrition_state": "ready",
                    "assumptions": f"根据已确认的同品项营养按份量换算（比例 {ratio:g}）", "nutrition_reference": ref(row)}
        return data

    def meal_item_create(self, cmd, payload):
        day = self.date(payload.local_date)
        meal = self.meal_group(day, payload.meal_type)
        data = self.food_data({**payload.model_dump(mode="json", exclude={"local_date"}), "meal_id": meal.id,
                               "source_reference": self.source}, nutrition_changed=True)
        self.create("meal_item", self.reuse_nutrition(data), day)

    def meal_item_update(self, cmd, payload):
        row = self.target("meal_item", cmd)
        changes = payload.changes.model_dump(mode="json", exclude_unset=True)
        if not changes or ("food" in changes and changes["food"] is None) or (
                "meal_type" in changes and changes["meal_type"] is None):
            raise Problem("VALIDATION_ERROR", "请填写有效修改内容")
        date_value = changes.pop("local_date", None)
        day = self.date(date.fromisoformat(date_value)) if date_value else row.local_date
        data = {**row.data, **changes}
        data["meal_id"] = self.meal_group(day, data["meal_type"]).id
        portion_changed = any(k in changes and changes[k] != row.data.get(k)
                              for k in ("food", "quantity", "unit", "grams"))
        if "nutrition" in changes or portion_changed:
            data = self.food_data(data, nutrition_changed="nutrition" in changes, portion_changed=portion_changed)
        self.change(row, data, day=day)

    def estimate_target(self, cmd, payload):
        row = self.target("meal_item", cmd, check=False)
        if row.content_version != payload.input_content_version or row.data.get("nutrition_source") == "user_provided":
            raise Problem("VERSION_CONFLICT", "食物份量或手填营养已有变化，请重新读取", 409, {"current": snapshot(row)})
        return row

    def meal_item_set_estimate(self, cmd, payload):
        row = self.estimate_target(cmd, payload)
        values = payload.nutrition.model_dump()
        if any(values[k] is None for k in NUTRIENTS):
            raise Problem("VALIDATION_ERROR", "估算需要给出热量和三大营养素")
        self.change(row, {**row.data, "nutrition": values, "nutrition_source": payload.source,
                          "nutrition_state": "ready", "assumptions": payload.assumptions}, derived=True)

    def meal_item_estimate_failed(self, cmd, payload):
        row = self.estimate_target(cmd, payload)
        if row.data.get("nutrition_state") != "ready":
            self.change(row, {**row.data, "nutrition_state": "failed"}, derived=True)

    def record_delete(self, cmd, payload):
        self.change(self.target(payload.resource_type, cmd), deleted=True)

    def operation_undo(self, cmd, payload):
        original = owned(self.db, Action, self.owner, str(payload.operation_id))
        if original.command not in REVERSIBLE or not original.changes:
            raise Problem("VALIDATION_ERROR", "此操作不支持撤销")
        for change in reversed(original.changes):
            before, after = change["before"], change["after"]
            row = get_resource(self.db, self.owner, after["resource_type"], after["id"], deleted=True)
            if row.content_version != after["content_version"] or (
                    payload.expected_resource_version is not None and row.version != payload.expected_resource_version
                    and row.kind != "meal_item"):
                raise Problem("VERSION_CONFLICT", "该记录随后已被修改", 409,
                              {"current": snapshot(row), "restore": before})
            if before is None and row.kind == "profile":
                self.account.timezone = "Asia/Shanghai"
                self.change(row, {})
                continue
            if before is None:
                self.change(row, deleted=True)
                continue
            data = {k: v for k, v in before.items() if k not in {
                "id", "version", "resource_type", "content_version", "created_at", "updated_at", "deleted", "local_date"}}
            day = date.fromisoformat(before["local_date"]) if before["local_date"] else None
            if row.kind == "meal_item" and not before["deleted"]:
                data["meal_id"] = self.meal_group(day, data["meal_type"]).id
            if row.kind == "meal" and data.get("status") == "skipped":
                items = select_resources(self.db, self.owner, "meal_item", day, day + timedelta(days=1))
                if any(i.data["meal_id"] == row.id for i in items):
                    raise Problem("VERSION_CONFLICT", "该餐现在已有食物，无法恢复未吃状态", 409)
            if row.kind == "profile":
                self.account.timezone = data.get("timezone", "Asia/Shanghai")
            self.change(row, data, day=day, deleted=before["deleted"])

    def profile_patch(self, cmd, payload):
        changes = payload.changes.model_dump(mode="json", exclude_unset=True)
        if not changes:
            raise Problem("VALIDATION_ERROR", "请选择要修改的档案字段")
        if payload.validity:
            if payload.validity.end <= payload.validity.start or set(changes) - {
                    "training_days", "days_per_week", "duration_minutes", "equipment", "restrictions"}:
                raise Problem("VALIDATION_ERROR", "临时限制需要有效日期和训练相关字段")
        if "timezone" in changes:
            try:
                ZoneInfo(changes["timezone"])
            except (ZoneInfoNotFoundError, TypeError, ValueError) as exc:
                raise Problem("VALIDATION_ERROR", "请选择有效时区") from exc
            self.account.timezone = changes["timezone"]
        if changes.get("birth_year") and changes["birth_year"] > self.today.year:
            raise Problem("VALIDATION_ERROR", "出生年份不能在未来")
        row = singleton(self.db, self.owner, "profile", "main")
        if row:
            version_check(row, cmd.expected_version)
        elif cmd.expected_version is not None:
            raise Problem("VERSION_CONFLICT", "档案版本已变化", 409)
        if not payload.validity:
            if row:
                self.change(row, {**row.data, **changes})
            else:
                self.create("profile", changes, key="main")
        for field, value in changes.items():
            if field == "timezone":
                continue
            data = {"field": field, "value": value, "content": f"{field}：{value}", "state": "effective",
                    "source": self.source, "valid_from": None, "valid_to": None}
            if payload.validity:
                data.update(valid_from=payload.validity.start.isoformat(), valid_to=payload.validity.end.isoformat())
            else:
                existing = singleton(self.db, self.owner, "memory", field)
                if existing:
                    self.change(existing, data, deleted=value in (None, []))
                    continue
                if value in (None, []):
                    continue
            self.create("memory", data, key=None if payload.validity else field)

    def memory_propose(self, cmd, payload):
        data = payload.model_dump(mode="json")
        if payload.valid_from and payload.valid_to and payload.valid_from >= payload.valid_to:
            raise Problem("VALIDATION_ERROR", "有效期终点必须晚于起点")
        self.create("memory", {**data, "state": "proposed", "source": self.source})

    def memory_confirm(self, cmd, payload):
        row = self.target("memory", cmd)
        if row.data["state"] != "proposed":
            raise Problem("VERSION_CONFLICT", "该记忆已处理", 409)
        self.change(row, {**row.data, "state": "effective"})

    def memory_patch(self, cmd, payload):
        row = self.target("memory", cmd)
        if row.data.get("field"):
            raise Problem("VALIDATION_ERROR", "请在档案中修改该字段")
        if payload.valid_from and payload.valid_to and payload.valid_from >= payload.valid_to:
            raise Problem("VALIDATION_ERROR", "有效期终点必须晚于起点")
        self.change(row, {**row.data, **payload.model_dump(mode="json")})

    def memory_delete(self, cmd, payload):
        row = self.target("memory", cmd)
        if row.data.get("field") and not row.data.get("valid_to"):
            profile = singleton(self.db, self.owner, "profile", "main")
            if profile:
                self.change(profile, {**profile.data, row.data["field"]: None})
        self.change(row, deleted=True)

    def plan_basis(self, kind, day):
        profile = profile_data(self.db, self.owner, day)
        evidence = dict(profile=profile, memory=effective_memory(self.db, self.owner, day))
        if kind == "nutrition":
            for name in ("height", "weight"):
                rows = metric_rows(self.db, self.owner, name)
                evidence[name] = snapshot(rows[0]) if rows else None
        return profile, evidence

    def validate_plan(self, kind, content, effective, accepted=False):
        profile, evidence = self.plan_basis(kind, effective)
        if kind == "nutrition":
            if "kcal" not in content:
                raise Problem("VALIDATION_ERROR", "营养目标需要每日热量和三大营养素")
            age = profile.get("age") or (self.today.year - profile["birth_year"] if profile.get("birth_year") else None)
            if profile.get("life_stage") in {"minor", "pregnant", "breastfeeding"} or (age is not None and age < 18):
                raise Problem("VALIDATION_ERROR", "当前情况仅提供记录和展示已有建议")
            requirements = {"年龄": age, "身高": evidence["height"],
                            "近期体重": evidence["weight"] and date.fromisoformat(evidence["weight"]["local_date"]) >=
                            self.today - timedelta(days=30),
                            "活动水平": profile.get("activity_level"), "目标": profile.get("goal")}
            missing = [key for key, val in requirements.items() if not val]
            if missing:
                raise Problem("INPUT_REQUIRED", "请补充：" + "、".join(missing))
            total = 4 * (content["protein"] + content["carbs"]) + 9 * content["fat"]
            if abs(total - content["kcal"]) > max(30, content["kcal"] * 0.02):
                raise Problem("VALIDATION_ERROR", f"三大营养素按 4/4/9 折算为 {total:g} 千卡，请核对目标热量",
                              details={"calculated_kcal": total, "requested_kcal": content["kcal"]})
            if self.source.get("model_version"):
                evidence_text = "；".join([content["rationale"], *content["assumptions"]])
                numeric_energy = re.compile(r"\d\s*(?:kcal|千卡|大卡|卡路里)|(?:每周|每星期)[^，,；。]{0,12}\d[^，,；。]{0,12}(?:kg|公斤|千克)", re.I)
                if numeric_energy.search(evidence_text):
                    raise Problem("VALIDATION_ERROR", "请把热量只写在结构字段 kcal 中；依据与假设只描述实测数据、活动和缺项")
                unknown = r"未(?:提供|记录|测量)|未知|缺失|不详"
                for metric, label, unit in (("height", "身高", "cm"), ("weight", "体重", "kg")):
                    measured = evidence[metric]["value"]
                    missing = re.search(rf"{label}[^，,；。]{{0,12}}(?:{unknown})|"
                                        rf"(?:{unknown})[^，,；。]{{0,8}}{label}", evidence_text)
                    estimated = re.search(rf"{label}\s*(?:先|按|约|暂|为|是|：|:)*\s*"
                                           r"(\d+(?:\.\d+)?)\s*(kg|公斤|千克|cm|厘米|m|米)", evidence_text, re.I)
                    if estimated:
                        value = float(estimated[1]) * (100 if estimated[2].lower() in {"m", "米"} else 1)
                    if missing or (estimated and abs(value - measured) > 0.5):
                        raise Problem("VALIDATION_ERROR", f"已有实测{label} {measured:g} {unit}，请引用该值",
                                      details={metric: {"value": measured, "unit": unit}})
            return evidence
        if "days" not in content:
            raise Problem("VALIDATION_ERROR", "请提供每个训练日的安排")
        missing = [key for key, value in {"训练目标": profile.get("goal"), "训练经验": profile.get("experience"),
                   "可训练天数": profile.get("training_days") or profile.get("days_per_week"),
                   "单次时长": profile.get("duration_minutes"), "场地器械": profile.get("equipment"),
                   "身体限制": profile.get("restrictions")}.items() if value is None]
        if missing and not (accepted and content["assumptions"]):
            raise Problem("INPUT_REQUIRED", "请补充或明确接受草稿假设：" + "、".join(missing))
        finish = date.fromisoformat(content["end"])
        start = date.fromisoformat(content["start"])
        days = content["days"]
        day_set = {date.fromisoformat(d["date"]) for d in days}
        if start != effective or (finish - start).days != 7:
            expected_end = (effective + timedelta(days=7)).isoformat()
            raise Problem("VALIDATION_ERROR", f"七天计划应从 {effective} 开始，end 填 {expected_end}（不含）",
                          details={"start": effective.isoformat(), "end_exclusive": expected_end})
        if len(day_set) != len(days) or any(not start <= d < finish for d in day_set):
            raise Problem("VALIDATION_ERROR", "训练日不得重复，日期必须处在开始日至结束日前一天")
        available = profile.get("training_days")
        count = profile.get("days_per_week") or (len(set(available)) if available else None)
        if (count and len(days) != count) or (available and any(d.weekday() not in available for d in day_set)):
            raise Problem("VALIDATION_ERROR", "练习天数或日期与已确认的时间安排不符")
        for day in days:
            effective_profile = profile_data(self.db, self.owner, date.fromisoformat(day["date"]))
            if effective_profile.get("duration_minutes") and day["duration_minutes"] > effective_profile["duration_minutes"]:
                raise Problem("VALIDATION_ERROR", "训练时长超出可用时间")
            equipment = set(effective_profile.get("equipment") or [])
            for exercise in day["exercises"]:
                if not exercise["minutes"] and not (exercise["sets"] and exercise["reps"]):
                    raise Problem("VALIDATION_ERROR", "每个动作需要组次或时长")
                if set(exercise["equipment"]) - equipment:
                    raise Problem("VALIDATION_ERROR", "训练动作需要尚未确认可用的器械")
        return evidence

    def schedule(self, kind):
        return singleton(self.db, self.owner, "schedule", kind)

    def draft_create(self, cmd, payload):
        kind, effective = payload.kind, payload.effective_from
        schedule = self.schedule(kind)
        current_schedule = schedule.version if schedule else 0
        if payload.base_schedule_version != current_schedule or effective < self.today:
            raise Problem("VERSION_CONFLICT", "生效日期或基础排程已变化，请重新生成草稿", 409,
                          {"schedule_version": current_schedule})
        content = payload.content.model_dump(mode="json")
        # An assumption flag comes from the accepted user message, never from model parameters alone.
        accepted = payload.accepted_assumptions and bool(self.source.get("assumptions_confirmed"))
        basis = self.validate_plan(kind, content, effective, accepted)
        current = plan_data(self.db, self.owner, kind, effective)
        work = next((r for r in select_resources(self.db, self.owner, "draft")
                     if r.data["kind"] == kind and r.data["state"] in {"draft", "stale"}), None)
        if work:
            if cmd.target_id is None or str(cmd.target_id) != work.id:
                raise Problem("VERSION_CONFLICT", "已有工作草稿，请先读取并指定其版本", 409, {"current": snapshot(work)})
            version_check(work, cmd.expected_version)
        base = current["current"]["plan"]["content"] if current["current"] else None
        data = {"kind": kind, "content": content, "state": "draft", "base_schedule_version": current_schedule,
                "effective_from": effective.isoformat(), "created_local_date": self.today.isoformat(),
                "basis_fingerprint": digest(basis), "basis": basis, "accepted_assumptions": accepted,
                "diff": self.plan_diff(base, content),
                "affected_schedule": [{"id": e["id"], "start": e["start"], "end": e["end"]}
                                      for e in ([current["current"]] if current["current"] else []) + current["future"]],
                "model_version": self.source.get("model_version"), "source": self.source}
        if work:
            self.change(work, data, day=effective)
        else:
            self.create("draft", data, effective)

    @staticmethod
    def plan_diff(base, content):
        if base is None:
            return {"summary": "首次采用"}
        result = {k: {"before": base.get(k), "after": content[k]}
                  for k in content if k != "days" and base.get(k) != content[k]}
        if "days" in content:
            before = {d["date"]: d for d in base["days"]}
            after = {d["date"]: d for d in content["days"]}
            result["days"] = [{"date": day, "before": before.get(day), "after": after.get(day)}
                              for day in sorted(before.keys() | after.keys()) if before.get(day) != after.get(day)]
        return result

    def draft_patch(self, cmd, payload):
        row = self.target("draft", cmd)
        if row.data["state"] not in {"draft", "stale"}:
            raise Problem("VERSION_CONFLICT", "该草稿已处理", 409)
        content = payload.changes.model_dump(mode="json")
        if payload.exercise_date or payload.exercise_index:
            if not isinstance(payload.changes, WorkoutPlan) or not payload.exercise_date or not payload.exercise_index:
                raise Problem("VALIDATION_ERROR", "局部修改需要训练日期和动作序号")
            original = row.data["content"]
            day = payload.exercise_date.isoformat()
            index = payload.exercise_index - 1
            new_day = next((d for d in content["days"] if d["date"] == day), None)
            old_day = next((d for d in original["days"] if d["date"] == day), None)
            if not new_day or not old_day or index >= min(len(new_day["exercises"]), len(old_day["exercises"])):
                raise Problem("VALIDATION_ERROR", "指定动作不存在")
            copied = {**old_day, "exercises": list(old_day["exercises"])}
            copied["exercises"][index] = new_day["exercises"][index]
            content = {**original, "days": [copied if d["date"] == day else d for d in original["days"]]}
        from .contracts import DraftCreate
        data = DraftCreate(kind=row.data["kind"], content=content, effective_from=row.local_date,
                           base_schedule_version=payload.base_schedule_version,
                           accepted_assumptions=row.data["accepted_assumptions"])
        if row.data["accepted_assumptions"]:
            self.source = {**self.source, "assumptions_confirmed": True}
        self.draft_create(cmd, data)

    def draft_restore(self, cmd, payload):
        from .contracts import DraftCreate
        from .models import Resource
        row = owned(self.db, Resource, self.owner, str(cmd.target_id))
        if row.kind not in {"nutrition_version", "workout_version"}:
            raise Problem("NOT_FOUND", "历史方案不存在", 404)
        version_check(row, cmd.expected_version)
        kind = row.kind.removesuffix("_version")
        content = dict(row.data["content"])
        if kind == "workout":
            offset = payload.effective_from - date.fromisoformat(content["start"])
            shift = lambda value: (date.fromisoformat(value) + offset).isoformat()
            content.update(start=shift(content["start"]), end=shift(content["end"]),
                           days=[{**d, "date": shift(d["date"])} for d in content["days"]])
        work = next((r for r in select_resources(self.db, self.owner, "draft")
                     if r.data["kind"] == kind and r.data["state"] in {"draft", "stale"}), None)
        if work:
            raise Problem("VERSION_CONFLICT", "请先处理该类型的工作草稿", 409)
        self.draft_create(cmd, DraftCreate(kind=kind, content=content, effective_from=payload.effective_from,
                                            base_schedule_version=payload.base_schedule_version))

    def draft_refresh(self, cmd, payload):
        from .contracts import DraftCreate
        row = self.target("draft", cmd)
        if row.data["state"] not in {"draft", "stale"}:
            raise Problem("VERSION_CONFLICT", "该草稿已处理", 409)
        data = row.data
        effective = row.local_date
        content = dict(data["content"])
        if effective < self.today:
            effective = self.today + timedelta(days=1)
            if data["kind"] == "workout":
                diff = effective - row.local_date
                shift = lambda value: (date.fromisoformat(value) + diff).isoformat()
                content.update(start=shift(content["start"]), end=shift(content["end"]),
                               days=[{**d, "date": shift(d["date"])} for d in content["days"]])
        schedule = self.schedule(data["kind"])
        if data["accepted_assumptions"]:
            self.source = {**self.source, "assumptions_confirmed": True}
        self.draft_create(cmd, DraftCreate(kind=data["kind"], content=content, effective_from=effective,
                                          base_schedule_version=schedule.version if schedule else 0,
                                          accepted_assumptions=data["accepted_assumptions"]))

    def draft_adopt(self, cmd, payload):
        row = self.target("draft", cmd, check=False)
        data = row.data
        if (data["state"] == "adopted" and data["adopted_draft_version"] == cmd.expected_version and
                data["base_schedule_version"] == payload.base_schedule_version):
            self.result = dict(data["adopted_result"])
            self.result["already_adopted"] = True
            return
        version_check(row, cmd.expected_version)
        kind = data["kind"]
        schedule = self.schedule(kind)
        schedule_version = schedule.version if schedule else 0
        if (data["state"] != "draft" or schedule_version != data["base_schedule_version"] or
                schedule_version != payload.base_schedule_version or
                digest(self.plan_basis(kind, row.local_date)[1]) != data["basis_fingerprint"]):
            raise Problem("VERSION_CONFLICT", "该草稿依据或排程已变化，请刷新后重新确认", 409,
                          {"current": snapshot(row), "schedule_version": schedule_version})
        if row.local_date < self.today or (row.local_date == self.today and
                data["created_local_date"] < self.today.isoformat() and kind == "nutrition"):
            raise Problem("VERSION_CONFLICT", "生效日状态已变化，请刷新草稿并确认日期", 409,
                          {"current": snapshot(row), "timing": "expired" if row.local_date < self.today else "effective_today"})
        effective = row.local_date.isoformat()
        plan = self.create(kind + "_version", {"content": data["content"], "basis": data["basis"],
                                               "schedule_version": schedule_version + 1, "draft_id": row.id,
                                               "draft_version": row.version, "adopted_at": now().isoformat(),
                                               "model_version": data.get("model_version")}, row.local_date, row.id)
        entries = []
        for entry in schedule.data["entries"] if schedule else []:
            if entry.get("cancelled") or (entry["end"] and entry["end"] <= effective):
                entries.append(entry)
            elif entry["start"] >= effective:
                entries.append({**entry, "cancelled": True})
            else:
                entries.append({**entry, "end": effective})
        entries.append({"id": plan.id, "start": effective, "end": data["content"].get("end") if kind == "workout" else None})
        if schedule:
            self.change(schedule, {"entries": entries})
        else:
            self.create("schedule", {"entries": entries}, key=kind)
        replaced = self.schedule_workouts(plan, row.local_date) if kind == "workout" else []
        self.result = {"plan": snapshot(plan), "effective_from": effective,
                       "schedule_version": schedule_version + 1, "replaced": replaced,
                       "affected_schedule": data["affected_schedule"]}
        self.change(row, {**data, "state": "adopted", "adopted_draft_version": row.version,
                          "adopted_result": self.result})

    def schedule_workouts(self, plan, effective):
        previous = [r for r in select_resources(self.db, self.owner, "workout_session", effective)
                    if r.data.get("plan_id") and r.data["schedule_state"] == "scheduled"]
        days = {d["date"]: d for d in plan.data["content"]["days"]}
        replaced = []
        for row in previous:
            day = row.local_date.isoformat()
            content = days.get(day)
            if row.data.get("log") or row.data.get("started_at"):
                days.pop(day, None)
                continue
            if row.data["description"] == content:
                days.pop(day)
                self.change(row, {**row.data, "plan_associations": [*row.data.get("plan_associations", []), plan.id]})
            else:
                replaced.append(row)
        created = {}
        for day, content in days.items():
            row = self.create("workout_session", {"description": content, "plan_id": plan.id,
                              "plan_associations": [plan.id], "schedule_state": "scheduled", "log": None},
                              date.fromisoformat(day))
            created[day] = row.id
        for row in replaced:
            self.change(row, {**row.data, "schedule_state": "replaced",
                              "replaced_by": created.get(row.local_date.isoformat())})
        return [ref(row) for row in replaced]

    def draft_discard(self, cmd, payload):
        row = self.target("draft", cmd)
        if row.data["state"] not in {"draft", "stale"}:
            raise Problem("VERSION_CONFLICT", "该草稿已处理", 409)
        self.change(row, {**row.data, "state": "discarded"})

    def workout_session_create(self, cmd, payload):
        day, at = self.date_time(payload.occurred_at, payload.local_date, "time" if payload.occurred_at else "date")
        data = payload.model_dump(mode="json", include={"status", "duration_minutes", "feeling"})
        self.create("workout_session", {"description": payload.description, "plan_id": None,
                    "schedule_state": "unplanned", "log": data, "occurred_at": at}, day)

    def workout_log_upsert(self, cmd, payload):
        row = self.target("workout_session", cmd)
        if row.data["schedule_state"] == "replaced" or row.local_date > self.today:
            raise Problem("VALIDATION_ERROR", "请为实际发生的有效训练记录执行情况")
        previous = row.data.get("log") or {"duration_minutes": None, "feeling": None}
        self.change(row, {**row.data, "log": {**previous, **payload.model_dump(mode="json", exclude_unset=True)}})

    def reminder_dismiss(self, cmd, payload):
        from .queries import reminders
        available = reminders(self.db, self.account)
        if not available:
            raise Problem("NOT_FOUND", "当前没有待处理的复盘提示", 404)
        reminder = available[0]
        if reminder["id"]:
            row = self.target("reminder", cmd)
            self.change(row, {**row.data, "state": "dismissed"})
        else:
            if cmd.target_id:
                raise Problem("NOT_FOUND", "当前提示已变化", 404)
            self.create("reminder", {"state": "dismissed", "end": reminder["end"]},
                        date.fromisoformat(reminder["start"]), reminder["start"])

    def review_save(self, cmd, payload):
        period = payload.period
        current = review_snapshot(self.db, self.owner, period.start, period.end)
        original = payload.snapshot
        if original.get("fingerprint") != payload.window_fingerprint:
            raise Problem("VALIDATION_ERROR", "复盘输入指纹不一致")
        self.create("review", {**period.model_dump(mode="json"), "report": payload.content,
                    "snapshot": original, "fingerprint": payload.window_fingerprint,
                    "stale": current["fingerprint"] != payload.window_fingerprint}, period.start)
        reminder = singleton(self.db, self.owner, "reminder", period.start.isoformat())
        if reminder:
            self.change(reminder, {**reminder.data, "state": "handled"})
        else:
            self.create("reminder", {"state": "handled", "end": period.end.isoformat()},
                        period.start, period.start.isoformat())

    def review_request(self, cmd, payload):
        from .harness import queue_special
        if payload.end > self.today + timedelta(days=1):
            raise Problem("VALIDATION_ERROR", "复盘范围不能包含未来日期")
        review_snapshot(self.db, self.owner, payload.start, payload.end)
        self.result = queue_special(self.db, self.account, "review", payload.model_dump(mode="json"))

    def meal_item_retry_estimate(self, cmd, payload):
        from .harness import queue_special
        row = self.target("meal_item", cmd)
        if row.data.get("nutrition_source") == "user_provided":
            raise Problem("VALIDATION_ERROR", "该记录当前使用手填营养")
        self.result = queue_special(self.db, self.account, "estimate", {**ref(row), "content_version": row.content_version})


def run_command(db, account, cmd: Command, key, *, origin="button", run=None, source=None, day=None):
    code = cmd.command_type
    if code not in PAYLOADS:
        raise Problem("VALIDATION_ERROR", "未知业务命令")
    if (code in INTERNAL and origin not in {"worker", "model"}) or (code in CONFIRMATION and origin == "model"):
        raise Problem("FORBIDDEN", "该操作需要明确的用户确认或内部授权", 403)
    if origin == "model" and code in {"meal.copy", "reminder.dismiss", "review.request", "meal_item.retry_estimate",
                                      "meal_item.estimate_failed", "draft.refresh"}:
        raise Problem("FORBIDDEN", "该操作不可由模型直接调用", 403)
    fingerprint = digest(cmd.model_dump(mode="json"))
    existing = lookup_action(db, account.id, key, fingerprint)
    if existing:
        return existing.result
    if cmd.source_reference:
        reference = cmd.source_reference
        row = get_resource(db, account.id, reference.resource_type, reference.resource_id)
        version_check(row, reference.version)
        if cmd.target_id and row.id != str(cmd.target_id):
            raise Problem("VALIDATION_ERROR", "操作目标与引用不一致")
    try:
        payload = PAYLOADS[code].model_validate(cmd.payload)
    except ValidationError as exc:
        raise Problem("VALIDATION_ERROR", "业务参数有误", details={"issues": exc.errors(
            include_input=False, include_context=False, include_url=False)}) from exc
    business = Business(db, account, day=day, run=run, source=source)
    getattr(business, code.replace(".", "_"))(cmd, payload)
    db.flush()
    action = Action(id=uid(), owner_id=account.id, run_id=run.id if run else None, key=key, fingerprint=fingerprint,
                    command=code, changes=business.changes, source=business.source)
    resources = [change["after"] for change in business.changes]
    refs = [{k: row[k] for k in ("id", "version", "resource_type")} for row in resources]
    event_id = event(db, account, "action.committed", run_id=action.run_id, refs=refs,
                     payload={"action_id": action.id, "command_type": code})
    categories = {item["resource_type"] for item in resources}
    if categories:
        category = "draft.updated" if "draft" in categories else "review.updated" if "review" in categories else "resource.updated"
        event_id = event(db, account, category, run_id=action.run_id, refs=refs)
    action.result = {"action_id": action.id, "operation_id": action.id, "status": "committed",
                     "command_type": code, "resources": refs, "result": {"items": resources, **business.result},
                     "event_id": event_id, "reversible": code in REVERSIBLE}
    db.add(action)
    return action.result
