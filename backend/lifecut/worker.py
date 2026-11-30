import json
import logging
import os
import re
import threading
import time
from datetime import date, timedelta

from pydantic import ValidationError
from sqlalchemy import delete, select, text

from . import local_intents, model
from .business import Business, run_command
from .contracts import Command, Estimate
from .core import Problem, Session, digest, local_time, now, settings, uid
from .harness import (MAX_SECONDS, account_time, actions_for, check_budget, claim, completed, fault,
                      finish, live, message_payload, reserve)
from .models import Event, Invocation, Message
from .queries import (effective_memory, meal_data, meal_day_window, metric_rows, metric_summary, plan_data,
                      profile_data, review_snapshot)
from .repository import get_resource, select_resources, singleton, snapshot, version_check

log = logging.getLogger("lifecut")


class Worker:
    def __init__(self, token):
        self.token = token
        self.run_id = token[1]
        self.stop_heartbeat = threading.Event()
        self.turn_scope = None
        self.references = []
        self.assumptions_confirmed = False

    def heartbeat(self):
        while not self.stop_heartbeat.wait(settings.heartbeat_seconds):
            try:
                with Session.begin() as db:
                    _, run = live(db, self.token)
                    run.lease_until = now() + timedelta(seconds=settings.lease_seconds)
            except Problem:
                return
            except Exception:
                log.exception("heartbeat_error run_id=%s", self.run_id)

    def state(self):
        with Session.begin() as db:
            owner, run = live(db, self.token)
            check_budget(run)
            messages = list(db.scalars(select(Message).where(Message.run_id == run.id, Message.role == "user")
                                      .order_by(Message.seq)))
            self.turn_scope = str(messages[-1].seq) if messages else "special"
            self.references = messages[-1].references if messages else []
            self.assumptions_confirmed = bool(messages and re.search(
                r"(?:接受|同意)(?:这些|以上|你说的|这个)?假设|按(?:这个|这些|上述)假设", messages[-1].text))
            return run, owner, messages, completed(db, run)

    def checkpoint(self, history):
        with Session.begin() as db:
            _, run = live(db, self.token)
            run.checkpoint = history

    def invocation_end(self, db, invocation, outcome, usage=None):
        row = db.get(Invocation, invocation)
        row.finished_at, row.outcome, row.usage = now(), outcome, usage

    def call(self, name, messages, *, tools=(), output=2000, checkpoint=None):
        for delay in (0, 1, 3):
            if delay:
                if self.stop_heartbeat.wait(delay):
                    raise Problem("CANCEL_REQUESTED", "用户已请求停止", 409)
            with Session.begin() as db:
                invocation, timeout = reserve(db, self.token, "model", name, model.config_version())
            fault("model_after_reserve")
            try:
                response, usage = model.request(messages, timeout, tools=tools, output=output)
            except Problem as exc:
                with Session.begin() as db:
                    live(db, self.token, allow_cancel=True)
                    self.invocation_end(db, invocation, exc.code)
                log.info("model_error run_id=%s invocation_id=%s code=%s", self.run_id, invocation, exc.code)
                if not exc.retryable or delay == 3 or not settings.model_ready:
                    raise
                continue
            with Session.begin() as db:
                _, run = live(db, self.token, allow_cancel=True)
                self.invocation_end(db, invocation, "discarded" if run.state == "cancel_requested" else "ok", usage)
                expired_budget = run.active_seconds >= MAX_SECONDS
                if run.state == "running" and not expired_budget and checkpoint is not None:
                    run.checkpoint = [*checkpoint, response]
            if run.state == "cancel_requested":
                raise Problem("CANCEL_REQUESTED", "用户已请求停止", 409)
            if expired_budget:
                check_budget(run)
            return response
        raise RuntimeError("Model retry loop terminated unexpectedly")

    def command(self, args, slot, *, origin="model"):
        key = f"run:{self.run_id}:{self.turn_scope}:{slot}"
        with Session.begin() as db:
            invocation, _ = reserve(db, self.token, "tool", args["command_type"], model.TOOLS_VERSION)
        try:
            cmd = Command.model_validate(args)
            with Session.begin() as db:
                db.execute(text("SET LOCAL transaction_timeout = '10s'"))
                account, run = live(db, self.token)
                check_budget(run)
                is_write = cmd.target_id and origin == "model" and cmd.command_type in {
                    "measurement.update", "meal_item.update", "draft.patch", "draft.discard",
                    "workout_log.upsert", "memory.patch", "draft.create"}
                matching_refs = [r for r in self.references if r["resource_type"] in {
                    "measurement.update": {"measurement"}, "meal_item.update": {"meal_item"},
                    "draft.patch": {"draft"}, "draft.discard": {"draft"}, "draft.create": {"draft"},
                    "workout_log.upsert": {"workout_session"}, "memory.patch": {"memory"}
                }.get(cmd.command_type, set())]
                source = {"type": "message" if run.context["kind"] == "message" else "worker",
                          "run_id": run.id, "model_version": model.config_version(),
                          "assumptions_confirmed": self.assumptions_confirmed}
                task_messages = db.scalars(select(Message.id).where(Message.run_id == run.id, Message.role == "user")
                                           .order_by(Message.seq.desc())).all()
                if task_messages:
                    source["message_id"] = task_messages[0]
                if origin == "model":
                    message = db.get(Message, source["message_id"])
                    previous = next((a for a in actions_for(db, run)
                                     if a.fingerprint == digest(cmd.model_dump(mode="json"))), None)
                    if previous:
                        self.invocation_end(db, invocation, "replayed")
                        return previous.result
                    self.guard_write(db, account, run, message, cmd)
                if is_write and matching_refs and not any(r["resource_id"] == str(cmd.target_id) and
                                                           r["version"] == cmd.expected_version for r in matching_refs):
                    raise Problem("VERSION_CONFLICT", "写入对象与用户选择的记录不一致", 409)
                result = run_command(db, account, cmd, key, origin=origin, run=run,
                                     source=source, day=run.task_date)
                self.invocation_end(db, invocation, "committed")
                fault("action_before_commit")
            fault("action_after_commit")
            return result
        except (Problem, ValidationError) as exc:
            with Session.begin() as db:
                live(db, self.token, allow_cancel=True)
                self.invocation_end(db, invocation, exc.code if isinstance(exc, Problem) else "VALIDATION_ERROR")
            raise

    @staticmethod
    def week_window(day, next_week=False):
        start = day - timedelta(days=day.weekday()) + timedelta(days=7 if next_week else 0)
        return {"start": start.isoformat(), "end_exclusive": (start + timedelta(days=7)).isoformat()}

    def guard_write(self, db, account, run, message, cmd):
        if cmd.command_type == "profile.patch":
            week = re.search(r"(这周|本周|下周|这星期|本星期|下星期)", message.text)
            cap = re.search(r"(?:只能|最多(?:只能)?|仅能)(?:训练|锻炼|练|运动)?\s*"
                            r"([1-7一二两三四五六七])\s*天", message.text)
            changes = cmd.payload.get("changes") or {}
            training_fields = {"training_days", "days_per_week", "duration_minutes", "equipment", "restrictions"}
            if week and cap and isinstance(changes, dict) and training_fields.intersection(changes):
                window = self.week_window(message.local_date, week[0].startswith("下"))
                limit = int(local_intents.number(cap[1]))
                expected = {"start": window["start"], "end": window["end_exclusive"]}
                if cmd.payload.get("validity") != expected or changes.get("days_per_week") != limit:
                    raise Problem("VALIDATION_ERROR", "请把明确的训练天数保存为临时档案字段，按消息所在自然周生效",
                                  details={"changes": {"days_per_week": limit}, "validity": expected})
        moving_meal = self.is_meal_date_correction(message.text, message.references)
        if cmd.command_type == "meal_item.create" and (moving_meal or local_intents.meal_date_move(message.text)):
            raise Problem("VALIDATION_ERROR", "更正饮食日期要移动原记录，不能在目标日期另建记录")
        whole_meal = bool(re.search(r"整餐|整顿|[这那](?:餐|顿)", message.text))
        if moving_meal and whole_meal and cmd.command_type == "meal_item.update":
            raise Problem("VALIDATION_ERROR", "移动整餐请使用 meal_move，不能只改其中一个食物")
        if cmd.command_type == "meal.move":
            if not moving_meal:
                raise Problem("VALIDATION_ERROR", "请先让用户明确要移动哪一餐及目标日期")
            cited = [r for r in message.references if r["resource_type"] == "meal_item"]
            if cited and not whole_meal:
                raise Problem("VALIDATION_ERROR", "这条引用只指定一项食物，请修改该项目的日期")
            if cited:
                meal = get_resource(db, account.id, "meal", cmd.target_id)
                if any(get_resource(db, account.id, "meal_item", r["resource_id"]).data["meal_id"] != meal.id
                       for r in cited):
                    raise Problem("VALIDATION_ERROR", "引用的食物不属于要移动的餐次")
        if moving_meal and cmd.command_type in {"meal.move", "meal_item.update"}:
            match = local_intents.meal_date_move(message.text)
            if match:
                destination = local_intents.named_date(match["destination"], message.local_date)
                payload = cmd.payload.get("changes", {}) if cmd.command_type == "meal_item.update" else cmd.payload
                if not destination or not isinstance(payload, dict) or payload.get("local_date") != destination.isoformat():
                    raise Problem("VALIDATION_ERROR", "请按用户指定的实际目标日期修改原记录")
                source_dates = re.findall(local_intents.DATE_WORD, match["source"])
                if len(source_dates) == 1:
                    kind = "meal" if cmd.command_type == "meal.move" else "meal_item"
                    original = get_resource(db, account.id, kind, cmd.target_id)
                    original_date = local_intents.named_date(source_dates[0], message.local_date)
                    if original.local_date != original_date:
                        raise Problem("VALIDATION_ERROR", "选中的记录不在用户指定的原日期")
        create_alternatives = {"meal_item.create": ("meal_item", "meal_item_update"),
                               "measurement.create": ("measurement", "measurement_update"),
                               "workout_session.create": ("workout_session", "workout_log_upsert")}
        if cmd.command_type in create_alternatives:
            kind, alternative = create_alternatives[cmd.command_type]
            if cmd.target_id or self.single_record_correction(message.text, message.references, kind):
                raise Problem("VALIDATION_ERROR", f"请用 {alternative} 修改原记录，不能新增重复记录")
        # Relative dates stay tied to the message that expressed the intent.
        if cmd.command_type == "meal_item.create" and re.search(r"(?:明天|后天)\s*(?:想|打算|计划|可能|准备)?(?:吃|喝)|(?:能不能|想|要不要)(?:吃|喝)", message.text):
            raise Problem("AMBIGUOUS_TARGET", "这条内容可能是计划，请确认实际吃过的项目")
        kinds = {"meal_item.update": ("meal_item", "food"),
                 "measurement.update": ("measurement", "metric"),
                 "workout_log.upsert": ("workout_session", None)}
        if cmd.command_type in kinds:
            kind, qualifier = kinds[cmd.command_type]
            if not any(r["resource_type"] == kind for r in message.references):
                row = get_resource(db, account.id, kind, cmd.target_id)
                label = row.data.get(qualifier) if qualifier else None
                if label and kind == "measurement":
                    from .queries import METRICS
                    label = METRICS.get(label)
                if re.search(r"刚才|上一条|那份|那次|(?:不是|改成|改为)", message.text):
                    dates = [row.local_date]
                    dates.append(local_intents.date_phrase(message.text, message.local_date))
                    date_qualified = bool(re.search(r"今天|昨天|前天|\d{4}-\d{2}-\d{2}", message.text))
                    named = bool(label and label in message.text)
                    matches = [r for r in select_resources(db, account.id, kind, limit=30)
                               if r.local_date in dates and (not date_qualified or r.local_date == dates[-1]) and
                               (not named or r.data.get(qualifier) == row.data.get(qualifier)) and
                               not (kind == "workout_session" and r.data["schedule_state"] == "replaced")]
                    if len(matches) > 1:
                        raise Problem("AMBIGUOUS_TARGET", "找到多个可修改的记录，请在卡片或详情中选择具体一条",
                                      details={"candidates": [
                                          f"{r.local_date} · {r.data.get('food', label or kind)} · v{r.version}"
                                          for r in matches[:6]]})
        if cmd.command_type == "draft.patch":
            local_change = re.search(r"(?:周|星期)([一二三四五六日天]).{0,6}第([一二三四五六七八九十1-9])个动作", message.text)
            if local_change:
                weekdays = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
                try:
                    target_day = date.fromisoformat(cmd.payload["exercise_date"])
                    idx = cmd.payload["exercise_index"]
                except (KeyError, ValueError, TypeError) as exc:
                    raise Problem("VALIDATION_ERROR", "指定动作的修改需要日期和动作序号") from exc
                if target_day.weekday() != weekdays[local_change[1]] or idx != local_intents.number(local_change[2]):
                    raise Problem("VALIDATION_ERROR", "修改范围与用户指定的日期或动作序号不一致")

    def read(self, name, args):
        with Session.begin() as db:
            invocation, _ = reserve(db, self.token, "tool", name, model.TOOLS_VERSION)
        try:
            with Session.begin() as db:
                db.execute(text("SET LOCAL transaction_timeout = '10s'"))
                account, run = live(db, self.token)
                if name == "ask_user":
                    if (not isinstance(args, dict) or set(args) - {"question", "candidates"} or
                            not isinstance(args.get("question"), str) or not 0 < len(args["question"]) <= 1400
                            or not isinstance(args.get("candidates", []), list) or
                            any(not isinstance(c, str) or len(c) > 160 for c in args.get("candidates", []))):
                        raise Problem("VALIDATION_ERROR", "澄清参数无效")
                    result = {"question": args["question"], "candidates": args.get("candidates", [])[:8]}
                else:
                    result = self.query(db, account, run.task_date, args)
                self.invocation_end(db, invocation, "ok")
                return result
        except Problem as exc:
            with Session.begin() as db:
                live(db, self.token, allow_cancel=True)
                self.invocation_end(db, invocation, exc.code)
            raise

    def query(self, db, account, day, args):
        if not isinstance(args, dict) or set(args) - {"section", "start", "end", "local_date"}:
            raise Problem("VALIDATION_ERROR", "查询参数无效")
        section = args.get("section")
        if args.get("local_date") and (section != "meals" or args.get("start") or args.get("end")):
            raise Problem("VALIDATION_ERROR", "饮食单日请只传 local_date，范围查询请传 start 和 end")
        try:
            start = date.fromisoformat(args["start"]) if args.get("start") else day - timedelta(days=7)
            end = date.fromisoformat(args["end"]) if args.get("end") else (day if section == "review_snapshot" else
                                                                         day + timedelta(days=1))
            if args.get("local_date"):
                start, end = meal_day_window(date.fromisoformat(args["local_date"]))
            elif section == "meals" and args.get("start") and args.get("end") and start == end:
                start, end = meal_day_window(start)
        except (ValueError, TypeError) as exc:
            raise Problem("VALIDATION_ERROR", "请使用 YYYY-MM-DD 日期") from exc
        if not start < end or (end - start).days > 90 or end > local_time(account).date() + timedelta(days=1):
            raise Problem("VALIDATION_ERROR", "请指定有效的查询日期范围")
        owner = account.id
        if section == "profile":
            return profile_data(db, owner, day)
        if section == "metrics":
            return metric_summary(db, owner)
        if section == "plans":
            values = [plan_data(db, owner, kind, day) for kind in ("nutrition", "workout")]
            return [{**p, "history": p["history"][-3:]} for p in values]
        if section == "meals":
            if (end - start).days > 14:
                raise Problem("VALIDATION_ERROR", "一次最多向模型查询 14 天的饮食明细")
            return meal_data(db, owner, start, end)
        if section == "drafts":
            return [snapshot(r) for r in select_resources(db, owner, "draft", limit=6)
                    if r.data["state"] in {"draft", "stale"}]
        if section == "workouts":
            return [snapshot(r) for r in select_resources(db, owner, "workout_session", start, end, limit=20)]
        if section == "memory":
            return effective_memory(db, owner, day)[:20]
        if section == "review_snapshot":
            return review_snapshot(db, owner, start, end)
        raise Problem("VALIDATION_ERROR", "未知查询范围")

    def estimate(self, item, slot, *, force=False):
        if not settings.model_ready:
            if force:
                raise Problem("MODEL_UNAVAILABLE", "模型尚未配置，食物记录已保留", 503, retryable=True)
            return None
        with Session.begin() as db:
            account, _ = live(db, self.token)
            actual = get_resource(db, account.id, "meal_item", item["id"])
            item = snapshot(actual)
        if item.get("nutrition_source") == "user_provided" or (item["nutrition_state"] == "ready" and not force):
            return None
        fields = {k: item.get(k) for k in ("food", "quantity", "unit", "grams", "note")}
        base = {"target_id": item["id"]}
        try:
            message = self.call("nutrition_estimate", [
                {"role": "system", "content": "对已摄入食物提供粗略营养估算。仅返回 JSON 对象，包含 nutrition(kcal, protein, carbs, fat) "
                    "及中文 assumptions(具体克数和用料)。不编造数据库或包装来源。"},
                {"role": "user", "content": json.dumps(fields, ensure_ascii=False)}], output=700)
            raw = (message["content"] or "").strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
            values = json.loads(raw)
            params = Estimate.model_validate({"input_content_version": item["content_version"], **values})
            return self.command({**base, "command_type": "meal_item.set_estimate",
                                 "payload": params.model_dump(mode="json")}, slot, origin="worker")
        except (Problem, ValueError, TypeError) as exc:
            if isinstance(exc, Problem) and exc.code in {"LEASE_LOST", "CANCEL_REQUESTED", "BUDGET_EXCEEDED", "VERSION_CONFLICT", "NOT_FOUND"}:
                raise
            self.command({**base, "command_type": "meal_item.estimate_failed",
                          "payload": {"input_content_version": item["content_version"]}}, slot + ":failed", origin="worker")
            raise Problem("ESTIMATE_FAILED", "食物已保存，营养估算失败。可单独补算营养。", 503, retryable=True) from exc

    def automatic_estimates(self, action):
        if action.get("command_type") not in {"meal_item.create", "meal_item.update"}:
            return []
        statuses = []
        for item in action["result"]["items"]:
            if item["resource_type"] != "meal_item":
                continue
            warning = None
            if item["nutrition_state"] != "ready":
                try:
                    self.estimate(item, "estimate:" + item["id"] + ":" + str(item["content_version"]))
                except Problem as exc:
                    if exc.code not in {"ESTIMATE_FAILED", "VERSION_CONFLICT", "NOT_FOUND"}:
                        raise
                    warning = exc.message
            with Session.begin() as db:
                account, _ = live(db, self.token)
                actual = get_resource(db, account.id, "meal_item", item["id"], deleted=True)
                status = {"id": actual.id, "food": actual.data["food"], "state": actual.data["nutrition_state"],
                          "source": actual.data.get("nutrition_source")}
                if actual.deleted_at or actual.content_version != item["content_version"]:
                    status["state"] = "changed"
                elif actual.data["nutrition_state"] == "ready":
                    status["nutrition"] = actual.data.get("nutrition")
                    status["assumptions"] = actual.data.get("assumptions")
                if warning:
                    status["warning"] = warning
                statuses.append(status)
        return statuses

    def review(self, params):
        with Session.begin() as db:
            account, _ = live(db, self.token)
            stats = review_snapshot(db, account.id, date.fromisoformat(params["start"]), date.fromisoformat(params["end"]))
        commentary = None
        if settings.model_ready:
            brief = {k: v for k, v in stats.items() if k not in {"refs", "fingerprint"}}
            response = self.call("review_summary", [
                {"role": "system", "content": "根据给定周期数据总结，并给出一般管理建议。明确数据不足。"
                    "用已记录摄入日均，不推断全天实际摄入、实际热量缺口或达标。"
                    "界面另行显示确切日期范围，不在正文重复起止日。无数据则写未记录或无法判断，"
                    "不要输出 null，也不要把空记录解释为实际零摄入。用中文。"},
                {"role": "user", "content": json.dumps(brief, ensure_ascii=False)}])
            commentary = response["content"]
        self.command({"command_type": "review.save", "payload": {"period": params, "content": commentary,
                     "snapshot": stats, "window_fingerprint": stats["fingerprint"]}}, "review", origin="worker")
        return "周期复盘已保存。"

    def context(self, run, account, messages, received_actions):
        with Session.begin() as db:
            account, _ = live(db, self.token)
            today = local_time(account).date()
            profile = profile_data(db, account.id, today)
            nutrition_inputs = {}
            if any(re.search(r"营养|减脂|减重|热量", msg.text) for msg in messages):
                for metric in ("height", "weight"):
                    rows = metric_rows(db, account.id, metric)
                    nutrition_inputs[metric] = ({"value": rows[0].data["value"], "unit": rows[0].data["unit"],
                                                 "measured_date": rows[0].local_date.isoformat()} if rows else None)
            summary = singleton(db, account.id, "conversation_summary", "main")
            memory = effective_memory(db, account.id, today)[:16]
            recent = list(db.scalars(select(Message).where(Message.owner_id == account.id,
                                  Message.seq < messages[-1].seq, Message.run_id != run.id)
                                  .order_by(Message.seq.desc()).limit(10)))
            latest_actions = []
            for row in select_resources(db, account.id, "meal_item", limit=6):
                latest_actions.append({**{k: row.data.get(k) for k in ("food", "quantity", "unit", "meal_type")},
                    "id": row.id, "version": row.version, "local_date": row.local_date.isoformat()})
            cited = []
            for ref in messages[-1].references:
                row = get_resource(db, account.id, ref["resource_type"], ref["resource_id"], deleted=True)
                committed_here = any(any(item["id"] == row.id and item["version"] == row.version
                                         for item in a["resources"]) for a in received_actions)
                if not committed_here:
                    version_check(row, ref["version"])
                cited.append(snapshot(row))
        stated_date = messages[-1].local_date
        basic = {"current_date": today.isoformat(), "timezone": account.timezone, "task": [
            {k: v for k, v in message_payload(msg).items() if k in {"text", "local_date", "references"}} for msg in messages],
            "selected_refs": cited, "nutrition_inputs": nutrition_inputs,
            "this_week": self.week_window(stated_date), "next_week": self.week_window(stated_date, True),
            "committed": [
                {"command": a["command_type"], "resources": a["resources"]} for a in received_actions]}
        required = {"role": "user", "content": json.dumps(basic, ensure_ascii=False)}
        extras = {"profile": profile, "effective_memory": [{k: fact.get(k) for k in ("content", "valid_from", "valid_to")}
                   for fact in memory], "recent_food": latest_actions, "history_summary": summary.data if summary else None,
                  "recent_transcript": [
            {"date": msg.local_date.isoformat(), "role": msg.role, "text": msg.text[:300]}
            for msg in reversed(recent)]}
        supplement = {"role": "user", "content": json.dumps(extras, ensure_ascii=False)}
        return [{"role": "system", "content": model.SYSTEM}, required, supplement]

    @staticmethod
    def single_record_correction(query, references, kind):
        return (any(r["resource_type"] == kind for r in references)
                and bool(re.search(r"改成|改为|修改|更正|纠正|不是|更新|这次|这条|这份", query))
                and not re.search(r"(?:另外|另|再|并|同时|还)(?:帮我)?(?:记|加|新增|录入)", query))

    @staticmethod
    def is_meal_date_correction(query, references):
        meal_scope = (any(r["resource_type"] == "meal_item" for r in references)
                      or re.search(r"餐|饭|食物|[这那]顿|饮食", query))
        return bool(meal_scope and (local_intents.meal_date_move(query)
                    or re.search(r"记错(?:了)?日期|日期(?:记错|错了|更正|纠正|改为|改到|改成)", query)))

    def exact_meal_move(self, message):
        move = local_intents.meal_date_move(message.text)
        if not move:
            return None
        source = re.sub(r"\s+", "", move["source"])
        whole = local_intents.EXPLICIT_MEAL.fullmatch(source)
        references = [r for r in message.references if r["resource_type"] == "meal_item"]
        if not whole and len(references) != 1:
            return None
        with Session.begin() as db:
            account, _ = live(db, self.token)
            service = Business(db, account, day=message.local_date)
            target_date = local_intents.named_date(move["destination"], message.local_date)
            if whole:
                source_date = local_intents.named_date(whole["date"], message.local_date)
                meal_type = local_intents.MEAL_NAMES[whole["meal"]]
                if move["meal"] and local_intents.MEAL_NAMES[move["meal"]] != meal_type:
                    return None
                if source_date is None or target_date is None:
                    raise Problem("VALIDATION_ERROR", "请检查要移动的原日期或目标日期")
                meal = singleton(db, account.id, "meal", f"{source_date}:{meal_type}")
                rows = service.meal_items(meal) if meal else []
                if not rows:
                    raise Problem("INPUT_REQUIRED", "原日期的这餐没有可移动的饮食记录，请确认是哪一餐")
                versions = {row.id: row.version for row in rows}
                if any(versions.get(ref["resource_id"]) != ref["version"] for ref in references):
                    raise Problem("VERSION_CONFLICT", "引用与原日期的餐次或当前记录版本不符", 409)
                return {"command_type": "meal.move", "target_id": meal.id, "expected_version": meal.version,
                        "payload": {"local_date": target_date.isoformat(),
                                    "items": [{"id": row.id, "version": row.version} for row in rows]}}
            ref = references[0]
            row = get_resource(db, account.id, "meal_item", ref["resource_id"])
            prefix = (r"(?:请|请帮我|帮我)?(?:把|将)?(?:这条|这份|这项|这个|"
                      + re.escape(row.data["food"]) + r")?(?:记录)?(?:的?日期(?:记错了|错了)?|记错日期了|记错了)?[，,]*")
            if not re.fullmatch(prefix, source) or move["meal"]:
                return None
            if target_date is None:
                raise Problem("VALIDATION_ERROR", "请检查目标日期")
            if target_date == row.local_date:
                raise Problem("VALIDATION_ERROR", "请选择不同的目标日期")
            return {"command_type": "meal_item.update", "target_id": row.id, "expected_version": ref["version"],
                    "payload": {"changes": {"local_date": target_date.isoformat()}}}

    def selected_tools(self, query, references=(), latest=None):
        groups = [
            (r"吃|喝|餐|饭|食|蛋|面|奶|份|碗|摄入|热量", {"meal_item_create", "meal_item_update", "meal_status_set"}),
            (r"身高|体重|体脂|围|公斤|斤|测量|称", {"measurement_create", "measurement_update"}),
            (r"方案|草稿|计划|目标", {"draft_create", "profile_patch"}),
            (r"(?:改|换|调|草稿|动作).{0,12}(?:草稿|动作|方案|周)|(?:方案|草稿|动作).{0,12}(?:改|换|调)", {"draft_patch"}),
            (r"恢复旧|回退|历史版本", {"draft_restore"}),
            (r"放弃草稿|丢弃草稿", {"draft_discard"}),
            (r"完成|练了|锻炼了|快走|跑了|运动了|跳过|执行|记录训练|计划外|做了", {"workout_session_create", "workout_log_upsert"}),
            (r"以后|这周|年龄|活动|器械|过敏|档案|岁|平时|每周|教练|限制", {"profile_patch"}),
            (r"记住|记忆|偏好|可能|喜欢|不确定", {"memory_propose", "memory_patch", "profile_patch"}),
            (r"复盘|总结|回顾", {"review_save"}),
        ]
        chosen = {"query", "ask_user"}
        for pattern, options in groups:
            if re.search(pattern, query):
                chosen |= options
        if len(chosen) == 2:
            chosen |= {"meal_item_create", "meal_item_update", "measurement_create", "measurement_update",
                       "profile_patch", "memory_propose", "workout_log_upsert", "workout_session_create"}
        if self.is_meal_date_correction(latest or query, references):
            chosen.discard("meal_item_create")
            chosen.update({"meal_move", "meal_item_update"})
        for kind, create, update in (
                ("meal_item", "meal_item_create", "meal_item_update"),
                ("measurement", "measurement_create", "measurement_update"),
                ("workout_session", "workout_session_create", "workout_log_upsert")):
            if self.single_record_correction(query, references, kind):
                chosen.discard(create)
                chosen.add(update)
        return [model.TOOLS[key] for key in sorted(chosen)]

    def rejected_tool(self, name, exc):
        with Session.begin() as db:
            invocation, _ = reserve(db, self.token, "tool", name[:64], model.TOOLS_VERSION)
            self.invocation_end(db, invocation, exc.code)
        return {"error": exc.payload()}

    def observe(self, name, arguments, index, history, allowed):
        try:
            args = json.loads(arguments)
        except (ValueError, TypeError):
            return self.rejected_tool(name, Problem("VALIDATION_ERROR", "工具参数需要有效 JSON"))
        if not isinstance(args, dict):
            return self.rejected_tool(name, Problem("VALIDATION_ERROR", "工具参数必须为对象"))
        tool = model.TOOLS.get(name)
        if tool is None or name not in allowed:
            return self.rejected_tool("unregistered_tool", Problem("FORBIDDEN", "工具未注册", 403))
        if tool.command and set(args) - {"target_id", "expected_version", "payload"}:
            return self.rejected_tool(name, Problem("VALIDATION_ERROR", "工具参数包含未声明字段"))
        try:
            if not tool.command:
                return self.read(name, args)
            if tool.command == "review.save":
                period = args.get("payload", {}).get("period", {})
                observations = [json.loads(h["content"]) for h in history if h["role"] == "tool" and h["name"] == "query"]
                source = next((v for v in reversed(observations) if isinstance(v, dict) and
                               v.get("fingerprint") and v.get("start") == period.get("start") and
                               v.get("end") == period.get("end")), None)
                if source is None:
                    raise Problem("VALIDATION_ERROR", "请先查询同一时间范围的复盘依据")
                args["payload"] = {**args["payload"], "snapshot": source, "window_fingerprint": source["fingerprint"]}
            result = self.command({"command_type": tool.command, **args}, index)
            nutrition_status = self.automatic_estimates(result)
            if nutrition_status:
                result = {**result, "nutrition_status": nutrition_status}
            return result
        except (ValidationError, ValueError, TypeError, AttributeError):
            return {"error": {"code": "VALIDATION_ERROR", "message": "请检查动作参数结构"}}
        except Problem as exc:
            if exc.code in {"LEASE_LOST", "CANCEL_REQUESTED", "BUDGET_EXCEEDED"}:
                raise
            return {"error": exc.payload()}

    @staticmethod
    def observation_summary(observation):
        if isinstance(observation, dict) and "command_type" in observation and "result" in observation:
            dates = {key: observation["result"][key] for key in ("from_date", "to_date", "meal_type")
                     if key in observation["result"]}
            return {"command": observation["command_type"], "status": "committed", **dates,
                    "resources": observation["resources"], "nutrition_status": observation.get("nutrition_status")}
        return observation

    def final_text(self, model_text):
        with Session.begin() as db:
            _, run = live(db, self.token)
            actions = actions_for(db, run)
        commands = {action.command for action in actions}
        if commands and commands <= {"draft.create", "draft.patch"}:
            drafts = [item for action in actions for item in action.result.get("result", {}).get("items", [])
                      if item["resource_type"] == "draft" and item.get("kind") == "nutrition"]
            if drafts:
                draft = drafts[-1]
                target = draft["content"]
                calculated = 4 * (target["protein"] + target["carbs"]) + 9 * target["fat"]
                return (f"已保存营养目标草稿，确认后自 {draft['effective_from']} 起适用。"
                        f"每日目标 {target['kcal']:g} 千卡，蛋白质 {target['protein']:g} g，"
                        f"碳水 {target['carbs']:g} g，脂肪 {target['fat']:g} g。"
                        f"三大营养素按 4/4/9 折算为 {calculated:g} 千卡。依据与假设见草稿卡片。")
        claim = re.compile(r"已(?:经)?(?:为你|替你|帮你|成功)?(?:保存|记录|采用|确认|删除|修改|更新|生效|提交)(?!的)"
                           r"|(?:保存|记录|采用|删除|修改|更新|提交)(?:了|成功|完成)")
        adoption_claim = re.compile(r"(?:已|已经|现在|成功).{0,11}(?:采用|生效|正式方案)|采用(?:成功|完成)")
        if commands and not commands.intersection({"draft.adopt"}):
            content = "\n".join(line for line in model_text.splitlines() if not adoption_claim.search(line))
        else:
            content = model_text
        if claim.search(content):
            if not commands:
                sentences = re.split(r"(?<=[。！？])|\n", content)
                return "".join(part for part in sentences if not claim.search(part)).strip() or "请选择要记录或修改的具体内容。"
            partial = [a for a in actions if a.command == "meal_item.estimate_failed"]
            return ("已提交的操作见下方卡片。" +
                    ("部分食物待补算营养，可在饮食记录中单独重试。" if partial else ""))
        return content.strip() or ("本次结果见下方卡片。" if commands else "请选择要处理的具体内容。")

    def react(self, run, account, messages, results):
        base = self.context(run, account, messages, results)
        history = list(run.checkpoint)
        tools = self.selected_tools(" ".join(msg.text for msg in messages), self.references, latest=messages[-1].text)
        schema = [tool.spec() for tool in tools]
        allowed = {tool.key for tool in tools}
        if model.input_size([base, schema]) > settings.input_tokens:
            base = base[:2]
        while True:
            pending = next((item for item in reversed(history) if item["role"] == "assistant"), None)
            if pending and not pending.get("tool_calls") and history[-1] is pending:
                content = (pending["content"] or "").strip()
                if not content:
                    raise Problem("MODEL_PROTOCOL", "模型未返回可展示结果", 503, retryable=True)
                content = self.final_text(content)
                if any(h["role"] == "tool" and isinstance(json.loads(h["content"]), dict) and
                       "error" in json.loads(h["content"]) for h in history):
                    # A later committed observation for the same tool supersedes its previous failure.
                    latest = {}
                    for h in history:
                        if h["role"] == "tool":
                            latest[h["name"]] = json.loads(h["content"])
                    unresolved = [item["error"] for item in latest.values() if isinstance(item, dict) and "error" in item]
                    if unresolved:
                        error = unresolved[-1]
                        if error["code"] in {"INPUT_REQUIRED", "AMBIGUOUS_TARGET"}:
                            return "waiting_input", error["message"], error
                        raise Problem(error["code"], error["message"], details=error.get("details"),
                                      retryable=error.get("retryable", False))
                return "succeeded", content, None
            observed_ids = {h["tool_call_id"] for h in history if h["role"] == "tool"}
            needs = [c for c in (pending or {}).get("tool_calls", []) if c["id"] not in observed_ids]
            if not needs:
                if model.input_size([base, history, schema]) > settings.input_tokens:
                    raise Problem("CONTEXT_LIMIT", "任务上下文接近预算上限，请缩小范围后继续")
                response = self.call("react", [*base, *history], tools=tools, checkpoint=history)
                history.append(response)
                continue
            for tool_call in needs:
                name, args = tool_call["function"]["name"], tool_call["function"]["arguments"]
                count = 0
                for previous in reversed([h for h in history if h["role"] == "assistant"][:-1]):
                    if any(c["function"] == tool_call["function"] for c in previous["tool_calls"]):
                        count += 1
                    else:
                        break
                if count >= 2:
                    raise Problem("NO_PROGRESS", "检测到相同动作连续重复，已停止")
                observation = self.observe(name, args, f"react:{len(history)}", history, allowed)
                summary = self.observation_summary(observation)
                encoded = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
                if model.input_size(encoded) > 3300:
                    encoded = json.dumps({"error": {"code": "CONTEXT_LIMIT",
                                          "message": "查询结果过长，请缩小日期范围"}}, ensure_ascii=False)
                history.append({"role": "tool", "tool_call_id": tool_call["id"], "name": name, "content": encoded})
                self.checkpoint(history)
                if name == "ask_user" and "question" in observation:
                    return "waiting_input", observation["question"], {
                        "code": "INPUT_REQUIRED", "message": observation["question"],
                        "details": {"candidates": observation["candidates"]}}

    def copy_meal(self, intent, completed_actions):
        receipt = next((a for a in completed_actions if a["command_type"] == "meal.copy"), None)
        if not receipt:
            with Session.begin() as db:
                _, run = live(db, self.token)
                run.context = {**run.context, "meal_copy": True}
            with Session.begin() as db:
                account, _ = live(db, self.token)
                source_day = intent.source_date
                if not source_day or intent.invalid_date:
                    raise Problem("INPUT_REQUIRED", "请告诉我要照搬哪一天的饮食。")
                if not intent.destination_date:
                    raise Problem("INPUT_REQUIRED", "请给出有效的目标日期，例如「记到今天」。")
                if not intent.source_meal:
                    raise Problem("INPUT_REQUIRED", f"{source_day} 要复制哪一餐？",
                                  details={"candidates": ["早餐", "午餐", "晚餐", "加餐"]})
                meal = singleton(db, account.id, "meal", f"{source_day}:{intent.source_meal}")
                rows = Business(db, account).meal_items(meal) if meal else []
                if not rows:
                    raise Problem("INPUT_REQUIRED", f"{source_day} 的这餐没有食物记录，请核对来源日期或餐次。")
                selected = local_intents.select_copy_items(rows, intent)
                if not selected:
                    names = "、".join(dict.fromkeys(row.data["food"] for row in rows))
                    raise Problem("INPUT_REQUIRED", f"这餐记录了{names}。请用「只要…」或「不吃…」指定要复制的食物。")
                args = {"command_type": "meal.copy", "target_id": meal.id, "expected_version": meal.version,
                        "payload": {"local_date": intent.destination_date.isoformat(),
                                    "meal_type": intent.destination_meal or intent.source_meal,
                                    "items": [{"id": row.id, "version": row.version} for row in selected]}}
            receipt = self.command(args, "meal-copy", origin="worker")
        result = receipt["result"]
        names = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐", "snack": "加餐"}
        target = f"{result['to_date']} {names.get(result['meal_type'], '未分类')}"
        count = len(result["items"])
        if not count:
            return "succeeded", f"{target} 已有本次选中的复制记录，无需重复添加。", None
        return "succeeded", f"已从 {result['from_date']} 复制 {count} 条食物到 {target}。", None

    def execute(self):
        run, account, messages, completed_actions = self.state()
        context = run.context
        if context["kind"] == "review":
            if any(action["command_type"] == "review.save" for action in completed_actions):
                return "succeeded", "周期复盘已保存。", None
            return "succeeded", self.review(context["input"]), None
        if context["kind"] == "estimate":
            if any(action["command_type"] == "meal_item.set_estimate" for action in completed_actions):
                return "succeeded", "指定食物的营养已更新。", None
            data = context["input"]
            with Session.begin() as db:
                owner, _ = live(db, self.token)
                row = get_resource(db, owner.id, "meal_item", data["id"])
                previous_failures = [a for a in completed_actions if a["command_type"] == "meal_item.estimate_failed"]
                if not previous_failures or row.content_version != data.get("content_version"):
                    version_check(row, data["version"])
            self.estimate(snapshot(row), "manual-estimate", force=True)
            return "succeeded", "指定食物的营养已更新。", None
        msg = messages[-1]
        text_value = msg.text
        if intent := local_intents.meal_copy_intent(messages):
            if local_intents.COPY_CANCEL.fullmatch(text_value):
                return "cancelled", "已取消餐食复制。", None
            return self.copy_meal(intent, completed_actions)
        if local_intents.ADOPT.fullmatch(text_value):
            if any(action["command_type"] == "draft.adopt" for action in completed_actions):
                return "succeeded", "正式方案已采用。", None
            eligible = [r for r in msg.references if r["resource_type"] == "draft"]
            if len(eligible) != 1:
                return "waiting_input", "请在草稿卡片上选择具体版本，再采用。", {"code": "INPUT_REQUIRED"}
            ref = eligible[0]
            with Session.begin() as db:
                owner, _ = live(db, self.token)
                row = get_resource(db, owner.id, "draft", ref["resource_id"])
                base = row.data["base_schedule_version"]
            self.command({"command_type": "draft.adopt", "target_id": ref["resource_id"],
                          "expected_version": ref["version"], "payload": {"base_schedule_version": base}},
                         "adopt", origin="confirmed_message")
            return "succeeded", "正式方案已采用。", None
        if re.search(r"(?:删除|删掉|清空).{0,5}(?:整餐|整顿)|(?:整餐|整顿).{0,6}(?:删除|删掉|清空)", text_value):
            return "waiting_input", "请在「饮食」中选择对应日期和餐次，核对本次删除的全部食物后确认。", {
                "code": "INPUT_REQUIRED"}
        if re.fullmatch(r"(?:删除|删掉)(?:选中|这条|这个)记录[。！ ]*", text_value):
            if any(action["command_type"] == "record.delete" for action in completed_actions):
                return "succeeded", "所选记录已删除。", None
            eligible = [r for r in msg.references if r["resource_type"] in {"measurement", "meal_item", "workout_session"}]
            if len(eligible) != 1:
                return "waiting_input", "请选择一条要删除的具体记录。", {"code": "INPUT_REQUIRED"}
            ref = eligible[0]
            self.command({"command_type": "record.delete", "target_id": ref["resource_id"],
                          "expected_version": ref["version"], "payload": {"resource_type": ref["resource_type"]}},
                         "delete", origin="confirmed_message")
            return "succeeded", "所选记录已删除。", None
        if re.fullmatch(r"(?:生成|查看|做)?(?:最近一周|这周截至今天)?(?:的)?(?:复盘|周报)[。！ ]*", text_value):
            today = msg.local_date
            start, end = (today - timedelta(days=today.weekday()), today + timedelta(days=1)) if (
                "截至今天" in text_value) else (today - timedelta(days=7), today)
            if any(action["command_type"] == "review.save" for action in completed_actions):
                return "succeeded", "周期复盘已保存。", None
            return "succeeded", self.review({"start": start.isoformat(), "end": end.isoformat()}), None
        if self.is_meal_date_correction(text_value, msg.references):
            moved = next((action for action in completed_actions if action["command_type"] in {
                          "meal.move", "meal_item.update"}), None)
            if moved and not run.checkpoint:
                day = moved["result"]["items"][0]["local_date"]
                return "succeeded", f"原饮食记录已移至 {day}。", None
            if not run.checkpoint and (command := self.exact_meal_move(msg)):
                result = self.command(command, "meal-date-move", origin="worker")
                day = result["result"]["items"][0]["local_date"]
                return "succeeded", f"原饮食记录已移至 {day}。", None
            if not settings.model_ready:
                raise Problem("INPUT_REQUIRED", "请提供原日期和餐次，或引用具体食物并填写要移到的日期")
        if settings.model_ready:
            return self.react(run, account, messages, completed_actions)
        commands = local_intents.parse(text_value, msg.local_date)
        if not commands and len(msg.references) == 1 and msg.references[0]["resource_type"] == "meal_item":
            ref = msg.references[0]
            with Session.begin() as db:
                owner, _ = live(db, self.token)
                target = get_resource(db, owner.id, "meal_item", ref["resource_id"])
                correction = local_intents.numeric_correction(text_value, ref, target.data)
                if correction:
                    commands = [correction]
        if commands:
            for index, command in enumerate(commands):
                self.command(command, f"local:{index}", origin="worker")
            has_food = any(cmd["command_type"].startswith("meal_item.") for cmd in commands)
            return "succeeded", "记录已保存。" + ("营养待估算。" if has_food else ""), None
        if re.search(r"想吃|能不能吃|明天.*(?:吃|喝)", text_value):
            return "succeeded", "保留为对话中的计划。等实际吃过后再记入饮食。", None
        raise Problem("MODEL_UNAVAILABLE", "模型未配置。可用明确的记录语句，例如「体重 70 kg」或「早餐吃了一个鸡蛋」，也可使用表单。",
                      503, retryable=True)

    def run(self):
        helper = threading.Thread(target=self.heartbeat, daemon=True)
        helper.start()
        try:
            try:
                status, message, error = self.execute()
            except Problem as exc:
                if exc.code == "LEASE_LOST":
                    return
                status = ("waiting_input" if exc.code in {"INPUT_REQUIRED", "AMBIGUOUS_TARGET"} else
                          "cancelled" if exc.code == "CANCEL_REQUESTED" else "failed")
                message, error = exc.message, exc.payload()
            except Exception:
                log.exception("worker_failure run_id=%s", self.run_id)
                status, message = "failed", "任务暂时失败，请查看已经提交的操作。"
                error = {"code": "WORKER_ERROR", "retryable": True, "message": message}
            with Session.begin() as db:
                account, run = live(db, self.token, allow_cancel=True)
                if run.state == "cancel_requested":
                    for row in db.scalars(select(Invocation).where(Invocation.run_id == run.id,
                                                                    Invocation.finished_at.is_(None))):
                        row.finished_at, row.outcome = now(), "cancelled"
                    status, message, error = "cancelled", "任务已停止。已提交的操作保留。", None
                finish(db, account, run, status, message, error)
                log.info("run_finished run_id=%s state=%s code=%s", run.id, status, (error or {}).get("code"))
        except Problem as exc:
            if exc.code != "LEASE_LOST":
                log.info("finish_error run_id=%s code=%s", self.run_id, exc.code)
        finally:
            self.stop_heartbeat.set()
            helper.join(timeout=1)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    name = os.getenv("WORKER_ID") or uid()
    last_cleanup = None
    while True:
        try:
            if last_cleanup != now().date():
                with Session.begin() as db:
                    db.execute(delete(Event).where(Event.created_at < now() - timedelta(days=30)))
                last_cleanup = now().date()
            with Session.begin() as db:
                token = claim(db, name)
            if token:
                Worker(token).run()
            else:
                time.sleep(0.45)
        except Exception:
            log.exception("worker_poll_error")
            time.sleep(2)


if __name__ == "__main__":
    main()
