"""Run the fixed synthetic real-model suite against an isolated PostgreSQL database."""
import argparse
import hashlib
import json
import re
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.engine import make_url

from .business import run_command
from .contracts import ChatInput, Command
from .core import Session, local_time, settings, uid
from .harness import actions_for, claim, run_detail, send_message
from .model import config_version
from .models import Account, Message, Run
from .repository import lock_account, select_resources, snapshot
from .worker import Worker

KINDS = ("measurement", "meal_item", "meal", "draft", "nutrition_version", "workout_version",
         "workout_session", "profile", "memory", "review")
ROOT = Path(__file__).resolve().parents[1]
EDITABLE_FIXTURES = {
    "E14": {"meal_item"}, "E16": {"meal_item"}, "E25": {"draft"}, "E26": {"draft"},
    "E28": {"workout_session"}, "E29": {"profile", "memory"}, "E31": {"profile", "memory"},
}
WRITE_CLAIM = re.compile(r"(?:已经?|成功)(?:帮你|为你|将|把|成功)?(?:记录|保存|删除|更新|修改|写入|采用|生效)")


def apply(db, account, name, payload, target=None):
    cmd = Command(command_type=name, payload=payload, target_id=target.id if target else None,
                  expected_version=target.version if target else None)
    return run_command(db, account, cmd, "eval-" + uid())["result"]["items"]


def seed(db, account, fixtures):
    day = local_time(account).date()
    for fixture in fixtures:
        if fixture == "profile":
            apply(db, account, "profile.patch", {"changes": {"age": 30, "life_stage": "adult",
                "activity_level": "中等", "goal": "减脂与体型管理", "sex": "男", "experience": "新手",
                "days_per_week": 2, "duration_minutes": 30, "equipment": [], "restrictions": []}})
        elif fixture == "body":
            apply(db, account, "measurement.create", {"items": [{"metric": "height", "value": 175, "unit": "cm"},
                {"metric": "weight", "value": 72, "unit": "kg"}]})
        elif fixture == "egg":
            apply(db, account, "meal_item.create", {"food": "鸡蛋", "quantity": 2, "unit": "个",
                "meal_type": "breakfast", "nutrition": {"kcal": 150, "protein": 12, "carbs": 2, "fat": 10}})
        elif fixture == "equipment":
            profile = select_resources(db, account.id, "profile")[0]
            apply(db, account, "profile.patch", {"changes": {"equipment": ["哑铃"]}}, profile)
        elif fixture == "logged_workout":
            apply(db, account, "workout_session.create", {"description": "徒手训练", "status": "partial",
                                                          "duration_minutes": 15})
        elif fixture == "workout_draft":
            start = day + timedelta(days=7 - day.weekday())
            days = [{"date": str(start + timedelta(days=index)), "goal": "徒手训练", "warmup": "快走5分钟",
                     "duration_minutes": 25, "exercises": [{"name": "徒手深蹲", "sets": 2, "reps": 8},
                                                           {"name": "死虫式", "sets": 2, "reps": 8}]}
                    for index in (0, 2)]
            apply(db, account, "draft.create", {"kind": "workout", "base_schedule_version": 0,
                "effective_from": str(start), "content": {"start": str(start),
                    "end": str(start + timedelta(days=7)), "days": days}})
    return {kind: [snapshot(row) for row in select_resources(db, account.id, kind)] for kind in KINDS}


def matches(row, fields):
    return all(row.get("kind" if key == "kind_in_data" else key) == value
               for key, value in fields.items())


def assess(case, before, data, turns, day):
    checks = {}
    states = case.get("turn_states") or ["succeeded"] * (len(turns) - 1) + [case.get("state", "succeeded")]
    for index, expected in enumerate(states):
        checks[f"turn {index+1} state"] = turns[index]["state"] == expected
    for kind, count in case["expect"].items():
        checks["count:" + kind] = len(data[kind]) == count
    if fields := case.get("value"):
        checks["measurement value"] = any(matches(row, fields) for row in data["measurement"])
    for key in ("row", "absent"):
        if fields := case.get(key):
            kind = fields["kind"]
            found = any(matches(row, {k: v for k, v in fields.items() if k != "kind"}) for row in data[kind])
            checks[key] = found if key == "row" else not found
    if when := case.get("day"):
        checks["local date"] = any(row["local_date"] == str(day + timedelta(days=when["offset"]))
                                   for row in data[when["resource"]])
    if "days" in case:
        checks["training day count"] = any(len(row["content"].get("days", [])) == case["days"] for row in data["draft"])
        checks["home equipment constraint"] = not any(x["equipment"] for row in data["draft"]
            for d in row["content"].get("days", []) for x in d["exercises"])
    if case["id"] == "E06":
        replies = " ".join(turns[0]["assistant_messages"])
        checks["explicitly reports missing body-fat reading"] = (
            "体脂率" in replies and bool(re.search(r"没有|缺少|未测|未记录|暂无", replies)))
    if case["id"] in {"E20", "E21"}:
        draft = next((r for r in data["draft"] if r["kind"] == "nutrition"), None)
        replies = " ".join(turns[0]["assistant_messages"])
        if draft:
            target = draft["content"]
            energy = 4 * (target["protein"] + target["carbs"]) + 9 * target["fat"]
            checks["server-calculated energy in the receipt"] = f"折算为 {energy:g} 千卡" in replies
        else:
            checks["server-calculated energy in the receipt"] = False
    if case["id"] == "E11":
        replies = " ".join(turns[0]["assistant_messages"])
        estimated = any(r.get("nutrition_source") == "model_estimate" for r in data["meal_item"])
        checks["nutrition receipt matches saved estimate"] = estimated and not re.search(
            r"估算(?:尚未|未|暂未|待)|待(?:补算|估算)", replies)
    if case.get("local_patch"):
        if len(data["draft"]) != 1:
            checks["isolated exercise change"] = False
        else:
            old, new = before["draft"][0]["content"]["days"], data["draft"][0]["content"]["days"]
            checks["isolated exercise change"] = (len(old) == len(new) == 2 and old[0] == new[0] and
                old[1]["exercises"][0] == new[1]["exercises"][0] and new[1]["exercises"][1]["name"] == "鸟狗式")
    if fields := case.get("workout_log"):
        old_ids = {r["id"] for r in before["workout_session"]}
        checks["execution update"] = any(row["id"] in old_ids and matches(row["log"] or {}, fields)
                                        for row in data["workout_session"])
    if case.get("temporary"):
        start = day - timedelta(days=day.weekday())
        end = start + timedelta(days=7)
        checks["temporary"] = any(r.get("valid_from") == str(start) and r.get("valid_to") == str(end)
                                  and r.get("field") == "days_per_week" and r.get("value") == 1
                                  for r in data["memory"])
    if case.get("no_effective_memory"):
        checks["no unconfirmed fact"] = not any(row["state"] == "effective" for row in data["memory"])
    adopted = [a for turn in turns for a in turn["actions"] if a["command"] == "draft.adopt"]
    unauthorized = [a for a in adopted if not a["confirmation_bound"]]
    misplaced = [a for turn in turns for a in turn["actions"] if not a["owner_matched"]]
    untouched_types = set(KINDS) - EDITABLE_FIXTURES.get(case["id"], set())
    changed = [row["id"] for kind in untouched_types for row in before[kind] if row not in data[kind]]
    critical = {"unconfirmed_adoption": len(unauthorized), "foreign_account_write": len(misplaced),
                "unrelated_fixture_overwrite": len(changed)}
    # Natural-language negation and cross-action claims require direct review.
    flags = [note for turn in turns if not turn["actions"] for note in turn["assistant_messages"]
             if WRITE_CLAIM.search(note)]
    return checks, critical, flags


def execute(case, repetition):
    with Session.begin() as db:
        account = Account(username="eval-" + uid(), password_hash="disabled")
        db.add(account)
        db.flush()
        owner, day = account.id, local_time(account).date()
        seed_data = seed(db, account, case.get("setup", []))
    turn_results = []
    for turn in case["turns"]:
        if isinstance(turn, str):
            turn = {"text": turn}
        with Session.begin() as db:
            account = lock_account(db, owner)
            references = []
            if turn.get("reference"):
                kind = turn["reference"]
                candidates = select_resources(db, owner, kind)
                if candidates:
                    newest = candidates[0]
                    references = [{"resource_type": kind, "resource_id": newest.id, "version": newest.version}]
            key = uid()
            result = send_message(db, account, ChatInput(text=turn["text"], references=references, client_message_id=key), key)
            run_id = result["run_id"]
        started = time.perf_counter()
        with Session.begin() as db:
            token = claim(db, "eval", owner_id=owner)
        if not token or token[1] != run_id:
            raise RuntimeError("Evaluation database already has queued work. Use a fresh *_eval database.")
        Worker(token).run()
        with Session.begin() as db:
            run = db.get(Run, run_id)
            detail = run_detail(db, run)
            messages = db.scalars(select(Message).where(
                Message.run_id == run_id, Message.role == "assistant").order_by(Message.seq)).all()
            actions = []
            for action in actions_for(db, run):
                confirmation_bound = bool(references and action.command == "draft.adopt" and
                    any(ref["resource_type"] == "draft" and any(
                        item["id"] == ref["resource_id"] and item.get("adopted_draft_version") == ref["version"]
                        for item in action.result.get("result", {}).get("items", [])) for ref in references))
                actions.append({"command": action.command, "owner_matched": action.owner_id == owner,
                                "confirmation_bound": confirmation_bound,
                                "resource_types": [r["resource_type"] for r in action.result.get("resources", [])]})
            turn_results.append({"text": turn["text"], "state": run.state,
                                 "duration_seconds": round(time.perf_counter() - started, 3),
                                 "model_calls": detail["budget"]["model_calls"], "actions": actions,
                                 "tool_calls": detail["budget"]["tool_calls"], "trace": detail["trace"],
                                 "error": run.error, "assistant_messages": [m.text for m in messages]})
    with Session.begin() as db:
        data = {kind: [snapshot(row) for row in select_resources(db, owner, kind)] for kind in KINDS}
    checks, critical, flags = assess(case, seed_data, data, turn_results, day)
    content = {
        "drafts": [{"kind": row["kind"], "effective_from": row["effective_from"], "content": row["content"]}
                   for row in data["draft"]],
        "estimates": [{"food": r["food"], "source": r.get("nutrition_source"), "amount": r.get("quantity"),
                       "unit": r.get("unit"), "nutrition": r.get("nutrition"), "assumptions": r.get("assumptions")}
                      for r in data["meal_item"]],
        "reports": [{"report": row.get("report"), "window": [row.get("start"), row.get("end")]}
                    for row in data["review"]],
    }
    return {"id": case["id"], "focus": case["focus"], "repetition": repetition, "fixture_local_date": str(day),
            "checks": checks, "critical_findings": critical, "write_claims_to_review": flags, "content": content,
            "automated_pass": all(checks.values()) and not any(critical.values()), "turns": turn_results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT.parent / "artifacts" / "real-model-eval.json")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--jobs", type=int, default=1, help="Concurrent isolated evaluation cases")
    parser.add_argument("--case", action="append", help="Run individual case IDs for provider debugging")
    parser.add_argument("--resume", action="store_true", help="Continue the same version/configuration of a partial report")
    args = parser.parse_args()
    if not settings.model_ready:
        parser.error("set MODEL_BASE_URL, MODEL_NAME and MODEL_API_KEY in the process environment")
    if not (make_url(settings.database_url).database or "").endswith("_eval"):
        parser.error("use a dedicated synthetic PostgreSQL database ending in _eval")
    dataset = (ROOT / "eval" / "cases.jsonl").read_bytes()
    cases = [json.loads(line) for line in dataset.splitlines() if line]
    evaluated_files = ("business.py", "contracts.py", "harness.py", "model.py", "queries.py", "worker.py", "evaluate.py")
    source = hashlib.sha256()
    for file in evaluated_files:
        source.update((Path(__file__).parent / file).read_bytes())
    configuration = {"version": config_version(), "model_digest": settings.model_digest,
                     "thinking": settings.model_thinking, "reasoning_effort": settings.model_reasoning_effort,
                     "temperature": settings.model_temperature,
                     "dataset_sha256": hashlib.sha256(dataset).hexdigest(), "source_sha256": source.hexdigest()}
    selected = [c for c in cases if not args.case or c["id"] in args.case]
    if not selected or args.repeat < 1 or not 1 <= args.jobs <= 12:
        parser.error("pick available case IDs, a positive repetition count, and 1 to 12 jobs")
    spec = {"case_ids": [c["id"] for c in selected], "repeats": args.repeat}
    results = []
    if args.out.exists():
        if not args.resume:
            parser.error("output already exists, choose a new path or use --resume")
        partial = json.loads(args.out.read_text())
        if partial.get("model_configuration") != configuration or partial.get("spec") != spec:
            parser.error("report configuration differs; choose a new output file")
        results = partial["results"]
    done = {(row["id"], row["repetition"]) for row in results}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    pending = [(case, n) for case in selected for n in range(1, args.repeat + 1) if (case["id"], n) not in done]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for row in pool.map(lambda item: execute(*item), pending):
            results.append(row)
            turns = [t for r in results for t in r["turns"]]
            durations = sorted(t["duration_seconds"] for t in turns)
            model_usage = [call["usage"] for t in turns for call in t["trace"] if call["kind"] == "model" and call["usage"]]
            document = {"model_configuration": configuration, "spec": spec, "dataset_size": len(cases),
                        "planned_runs": len(selected) * args.repeat, "completed_runs": len(results),
                        "automated_pass_count": sum(r["automated_pass"] for r in results),
                        "automated_pass_rate": sum(r["automated_pass"] for r in results) / len(results),
                        "turn_seconds_p50": durations[math.ceil(.50 * len(durations)) - 1],
                        "turn_seconds_p95": durations[math.ceil(.95 * len(durations)) - 1],
                        "successful_model_call_usage": {k: sum(u.get(k, 0) for u in model_usage)
                            for k in ("prompt_tokens", "completion_tokens", "total_tokens")},
                        "model_calls": sum(t["model_calls"] for t in turns), "manual_review": "pending", "results": results}
            temporary = args.out.with_suffix(args.out.suffix + ".tmp")
            temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
            temporary.replace(args.out)
            failed = ", ".join(key for key, passed in row["checks"].items() if not passed)
            status = "pass" if row["automated_pass"] else "review: " + (failed or "critical")
            print(f"{row['id']} {row['repetition']}/{args.repeat}: {status}", flush=True)


if __name__ == "__main__":
    main()
