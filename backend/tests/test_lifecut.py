import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from lifecut.api import app, read_events
from lifecut.business import run_command
from lifecut.contracts import ChatInput, Command
from lifecut.core import Problem, Session, now, uid
from lifecut.harness import change_run, claim, send_message
from lifecut.models import Account, Event, Invocation, Message, Resource, Run
from lifecut.repository import lock_account
from lifecut.worker import Worker

API = "/api/v1"


def post(client, route, body, key=None):
    return client.post(API + route, headers={"Idempotency-Key": key or uid()}, json=body)


def command(client, kind, payload=None, target=None, key=None, status=200):
    data = {"command_type": kind, "payload": payload or {}}
    if target:
        data.update(target_id=target["id"], expected_version=target["version"])
    response = post(client, "/commands", data, key)
    assert response.status_code == status, response.text
    if status >= 400:
        return response.json()["error"]
    return response.json()


def logical(client, route):
    response = client.get(API + route)
    assert response.status_code == 200, response.text
    return response.json()


def yesterday(client):
    return (date.fromisoformat(logical(client, "/bootstrap")["local_date"]) - timedelta(days=1)).isoformat()


def enqueue(client, sentence, references=None, key=None, **kwargs):
    message = {"text": sentence, "client_message_id": key or uid(), "references": references or [], **kwargs}
    response = post(client, "/messages", message, message["client_message_id"])
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


def process():
    with Session.begin() as db:
        token = claim(db, "test-inline")
    if token:
        Worker(token).run()
    return token


def food(client, day=None, name="鸡蛋", **kwargs):
    body = {"food": name, "quantity": 2, "unit": "个", "meal_type": "breakfast", **kwargs}
    if day:
        body["local_date"] = day
    return command(client, "meal_item.create", body)


def measurements(client, items, day=None):
    return command(client, "measurement.create", {"items": [
        {"metric": key, "value": value, "unit": unit, **({"side": side[0]} if side else {})}
        for key, value, unit, *side in items], **({"local_date": day} if day else {})})


def resource(result, index=0):
    return result["result"]["items"][index]


def internal(owner, kind, payload, target):
    with Session.begin() as db:
        account = lock_account(db, owner)
        return run_command(db, account, Command(command_type=kind, target_id=target["id"], payload=payload),
                           "test-" + uid(), origin="worker")


def worker_process(stage=None, model=False):
    env = os.environ.copy()
    if stage:
        env.update(LIFECUT_TEST_FAULTS="1", LIFECUT_FAULT_STAGE=stage)
    if model:
        env.update(MODEL_BASE_URL="http://127.0.0.1:9", MODEL_NAME="fixture", MODEL_API_KEY="test")
    return subprocess.Popen([sys.executable, "-m", "lifecut.worker"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_until(fn, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError("timed out waiting for condition")


def test_auth_empty_snapshot_csrf_logout(client):
    boot = logical(client, "/bootstrap")
    assert len(boot["metrics"]) == 9 and all(not metric for metric in boot["metrics"].values())
    assert not boot["profile"]
    assert client.post(API + "/commands", json={"command_type": "meal_item.create"},
                       headers={"Idempotency-Key": uid(), "X-CSRF-Token": "invalid"}).status_code == 403
    assert client.post(API + "/auth/logout", json={}).status_code == 200
    assert client.get(API + "/bootstrap").status_code == 401
    assert client.get(API + "/events").status_code == 401


def test_measurements_units_backfill_bmi_and_sides(client):
    enqueue(client, "体重 140 斤")
    process()
    boot = logical(client, "/bootstrap")
    assert boot["metrics"]["weight"]["unspecified"]["value"] == 70
    assert boot["metrics"]["weight"]["unspecified"]["original_unit"] == "斤"
    assert not boot["metrics"]["bmi"] and not boot["metrics"]["body_fat"]
    measurements(client, [("weight", 69, "kg"), ("height", 1.75, "m"),
                          ("arm", 30, "cm", "left"), ("arm", 31, "cm", "right")])
    measurements(client, [("weight", 68, "公斤")], yesterday(client))
    metrics = logical(client, "/metrics?metric=weight")
    assert metrics["current"]["value"] == 69 and len(metrics["records"]) == 3 and len(metrics["trend"]) == 2
    assert logical(client, "/metrics?metric=bmi")["current"]["value"] == 22.5
    assert logical(client, "/metrics?metric=arm")["current"] is None
    assert logical(client, "/metrics?metric=arm&side=left")["current"]["value"] == 30
    assert logical(client, "/metrics?metric=arm&side=right")["current"]["value"] == 31


def test_unknown_nutrition_successive_meals_and_planned_food(client):
    day = yesterday(client)
    enqueue(client, "补记昨天早餐吃了两个鸡蛋")
    process()
    enqueue(client, "昨天早餐还喝了一杯牛奶")
    process()
    enqueue(client, "明天想吃火锅")
    process()
    result = logical(client, "/meals?local_date=" + day)["days"][0]
    assert result["item_count"] == result["missing_count"] == 2
    assert result["totals"]["kcal"] is None and result["recorded_delta"] is None
    assert len(result["meals"]) == 1
    eggs = next(r for r in result["meals"][0]["items"] if r["food"] == "鸡蛋")
    enqueue(client, "鸡蛋不是两个，是一个", [{"resource_type": "meal_item", "resource_id": eggs["id"], "version": 1}])
    process()
    day_data = logical(client, "/meals?local_date=" + day)["days"][0]
    assert sorted((r["food"], r["quantity"]) for r in day_data["meals"][0]["items"]) == [("牛奶", 1), ("鸡蛋", 1)]
    assert logical(client, "/meals?local_date=" + logical(client, "/bootstrap")["local_date"])["days"][0]["item_count"] == 0


def test_nutrition_estimates_undo_and_content_version_conflict(client, account):
    created = food(client)
    item = resource(created)
    values = {"kcal": 150, "protein": 12, "carbs": 2, "fat": 10}
    estimate = {"input_content_version": 1, "nutrition": values, "assumptions": "按每个 50 克估算"}
    derived = resource(internal(account, "meal_item.set_estimate", estimate, item))
    assert derived["version"] == 2 and derived["content_version"] == 1
    undone = command(client, "operation.undo", {"operation_id": created["operation_id"]})
    assert resource(undone)["deleted"]
    with pytest.raises(Problem):
        internal(account, "meal_item.set_estimate", estimate, item)
    another = resource(food(client))
    revised = command(client, "meal_item.update", {"changes": {"quantity": 1}}, another)
    with pytest.raises(Problem, match="份量"):
        internal(account, "meal_item.set_estimate", estimate, another)
    deleted = command(client, "record.delete", {"resource_type": "meal_item"}, resource(revised))
    restored = command(client, "operation.undo", {"operation_id": deleted["operation_id"]})
    assert resource(restored)["quantity"] == 1 and not resource(restored)["deleted"]
    command(client, "operation.undo", {"operation_id": revised["operation_id"]}, status=409)


def test_confirmed_nutrition_reuse_and_failed_manual_reestimate(client, account):
    food(client, nutrition={"kcal": 150, "protein": 12, "carbs": 2, "fat": 10})
    item = resource(food(client, quantity=1))
    assert item["nutrition_source"] == "confirmed_match" and item["nutrition"]["kcal"] == 75
    bowl = resource(food(client, name="牛肉面", quantity=1, unit="碗"))
    failed = resource(internal(account, "meal_item.estimate_failed", {"input_content_version": 1}, bowl))
    out = command(client, "meal_item.retry_estimate", {}, failed, status=202)
    process()
    run = logical(client, "/runs/" + out["result"]["run_id"])
    assert run["state"] == "failed" and run["error"]["code"] == "MODEL_UNAVAILABLE"
    assert logical(client, "/meals")["days"][-1]["item_count"] == 3


def target(client, base, day, kcal):
    return resource(command(client, "draft.create", {"kind": "nutrition", "effective_from": day, "base_schedule_version": base,
        "content": {"kcal": kcal, "protein": 100, "fat": 60, "carbs": (kcal - 940) / 4, "rationale": "合成测试目标"}}))


def adopt(client, draft, base=None, status=200):
    return command(client, "draft.adopt", {"base_schedule_version": draft["base_schedule_version"] if base is None else base},
                   draft, status=status)


def test_nutrition_draft_dates_competing_future_and_duplicate_adoption(client):
    day = date.fromisoformat(logical(client, "/bootstrap")["local_date"])
    tomorrow = day + timedelta(days=1)
    precheck = command(client, "draft.create", {"kind":"nutrition","effective_from":str(day),
        "base_schedule_version":0,"content":{"kcal":1800,"protein":100,"carbs":215,"fat":60,"rationale":"测试"}}, status=422)
    assert precheck["code"] == "INPUT_REQUIRED"
    command(client, "profile.patch", {"changes": {"age": 30, "activity_level": "中等", "goal": "体型管理"}})
    measurements(client, [("height", 175, "cm"), ("weight", 70, "kg")])
    a = target(client, 0, str(day), 1800)
    assert logical(client, "/plans/current?kind=nutrition")["current"] is None
    first = adopt(client, a)
    assert adopt(client, a)["result"]["plan"]["id"] == first["result"]["plan"]["id"]
    b = target(client, 1, str(tomorrow), 1900)
    adopt(client, b)
    c = target(client, 2, str(tomorrow), 2000)
    adopt(client, c)
    view = logical(client, "/plans/current?kind=nutrition")
    assert view["schedule_version"] == 3 and view["current"]["plan"]["content"]["kcal"] == 1800
    assert len(view["future"]) == 1 and view["future"][0]["plan"]["content"]["kcal"] == 2000
    assert next(row for row in view["history"] if row["plan"]["content"]["kcal"] == 1900)["cancelled"]
    assert adopt(client, c, base=1, status=409)["code"] == "VERSION_CONFLICT"


def test_nutrition_confirmation_on_effective_day_requires_refresh(client, account):
    today = logical(client, "/bootstrap")["local_date"]
    command(client, "profile.patch", {"changes": {"age": 28, "activity_level": "中等", "goal": "体型管理"}})
    measurements(client, [("height", 170, "cm"), ("weight", 69, "kg")])
    draft = target(client, 0, today, 1800)
    with Session.begin() as db:
        row = db.get(Resource, draft["id"])
        row.data = {**row.data, "created_local_date": yesterday(client)}
    assert adopt(client, draft, status=409)["details"]["timing"] == "effective_today"
    refreshed = resource(command(client, "draft.refresh", {}, draft))
    assert refreshed["version"] == draft["version"] + 1 and refreshed["effective_from"] == today
    assert adopt(client, refreshed)["result"]["effective_from"] == today


def test_workout_local_patch_and_replaced_instances(client):
    day = date.fromisoformat(logical(client, "/bootstrap")["local_date"])
    profile = resource(command(client, "profile.patch", {"changes":{"goal":"体型管理","experience":"新手",
            "days_per_week":2,"duration_minutes":35,"equipment":[],"restrictions":[]}}))
    def workout(d, goal):
        return {"date":str(d),"goal":goal,"warmup":"活动关节五分钟","duration_minutes":25,
                "exercises":[{"name":"徒手深蹲","sets":2,"reps":10},{"name":"平板支撑","minutes":1}]}
    content = {"start":str(day),"end":str(day+timedelta(days=7)),
               "days":[workout(day,"核心"),workout(day+timedelta(days=2),"全身")]}
    draft = resource(command(client,"draft.create",{"kind":"workout","effective_from":str(day),
                "base_schedule_version":0,"content":content}))
    proposal = {**content, "days": [workout(day,"被模型误改"),workout(day+timedelta(days=2),"被模型误改")]}
    proposal["days"][1]["exercises"][1]["name"] = "鸟狗式"
    revised = resource(command(client,"draft.patch",{"base_schedule_version":0,"changes":proposal,
                        "exercise_date":str(day+timedelta(days=2)),"exercise_index":2},draft))
    assert revised["content"]["days"][0] == draft["content"]["days"][0]
    assert revised["content"]["days"][1]["goal"] == "全身"
    assert revised["content"]["days"][1]["exercises"][1]["name"] == "鸟狗式"
    adopt(client,draft,status=409)
    adopt(client,revised)
    rows = logical(client,"/workouts")["items"]
    today = next(r for r in rows if r["local_date"] == str(day))
    log = resource(command(client,"workout_log.upsert",{"status":"partial","duration_minutes":12},today))
    command(client,"workout_log.upsert",{"status":"completed","duration_minutes":25},log)
    future_old = next(r for r in rows if r["local_date"] != str(day))
    content["days"][1]["goal"] = "灵活性"
    later = resource(command(client,"draft.create",{"kind":"workout","effective_from":str(day),
                    "base_schedule_version":1,"content":content}))
    adopt(client,later)
    rows = logical(client,"/workouts")["items"]
    assert len([r for r in rows if r["local_date"] == str(day)]) == 1
    assert next(r for r in rows if r["id"] == today["id"])["log"]["status"] == "completed"
    replacement = next(r for r in rows if r["id"] == future_old["id"])
    assert replacement["schedule_state"] == "replaced" and replacement["replaced_by"]


def test_review_stale_on_new_backfill_and_dismiss_without_generating(client):
    assert not logical(client,"/reviews")["reports"]
    assert logical(client,"/bootstrap")["reminders"]
    command(client,"reminder.dismiss")
    assert not logical(client,"/bootstrap")["reminders"]
    day = date.fromisoformat(logical(client, "/bootstrap")["local_date"])
    command(client,"review.request",{"start":str(day-timedelta(days=7)),"end":str(day)},status=202)
    process()
    report = logical(client,"/reviews")["reports"][0]
    assert not report["stale"] and report["snapshot"]["intake"]["recorded_days"] == 0
    food(client,str(day-timedelta(days=2)),name="牛奶",quantity=1,unit="杯",
         nutrition={"kcal":120,"protein":7,"carbs":10,"fat":6})
    latest = logical(client,"/reviews")["reports"][0]
    assert latest["stale"] and latest["snapshot"] == report["snapshot"]


def test_temporary_memory_and_clear_profile(client):
    today = date.fromisoformat(logical(client,"/bootstrap")["local_date"])
    first = command(client,"profile.patch",{"changes":{"equipment":["哑铃"],"days_per_week":3}})
    prof = resource(first)
    command(client,"profile.patch",{"changes":{"days_per_week":2},"validity":{
        "start":str(today-timedelta(days=3)), "end":str(today)}},prof)
    assert logical(client,"/bootstrap")["profile"]["days_per_week"] == 3
    command(client,"profile.patch",{"changes":{"equipment":[]}},prof)
    memory = logical(client,"/memory")["items"]
    assert any(r.get("field") == "equipment" and not r["active"] for r in memory)
    proposal = resource(command(client,"memory.propose",{"content":"可能更喜欢无糖酸奶"}))
    assert not next(r for r in logical(client,"/memory")["items"] if r["id"] == proposal["id"])["active"]
    command(client,"memory.confirm",{},proposal)
    assert next(r for r in logical(client,"/memory")["items"] if r["id"] == proposal["id"])["active"]


def test_request_replays_and_concurrent_edits(client):
    key = uid()
    run = enqueue(client,"体重 70 kg",key=key)
    assert enqueue(client,"体重 70 kg",key=key) == run
    assert post(client,"/messages",{"client_message_id":key,"text":"体重 71 kg"}).status_code == 409
    item = resource(food(client))
    body = {"command_type":"meal_item.update","target_id":item["id"],"expected_version":item["version"]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda n: post(client,"/commands",{**body,"payload":{"changes":{"quantity":n}}}).status_code,[1,3]))
    assert sorted(statuses) == [200,409]
    assert command(client,"measurement.create",{"items":[{"metric":"height","value":175,"unit":"cm"}]},key="collision")
    assert command(client,"measurement.create",{"items":[{"metric":"height","value":170,"unit":"cm"}]},key="collision",
                   status=409)["code"] == "IDEMPOTENCY_CONFLICT"
    process()
    assert len(logical(client,"/conversation/messages")["items"]) == 2


@pytest.mark.parametrize("stage", ["action_before_commit", "action_after_commit"])
def test_process_crash_record_once_and_budget_persists(client, stage):
    run = enqueue(client,"体重 70 kg")
    killed = worker_process(stage)
    try:
        assert killed.wait(timeout=10) == 75
    finally:
        if killed.poll() is None:
            killed.kill()
    observed = logical(client, "/metrics?metric=weight")["records"]
    assert len(observed) == (1 if stage == "action_after_commit" else 0)
    next_worker = worker_process()
    try:
        reading = wait_until(lambda: (r if (r := logical(client,"/runs/"+run))["state"] == "succeeded" else None))
        assert reading["attempt"] == 2
        assert reading["budget"]["tool_calls"] == 2
        assert len(logical(client,"/metrics?metric=weight")["records"]) == 1
        assert len(reading["completed"]) == 1
    finally:
        next_worker.terminate()
        next_worker.wait(timeout=5)


def test_late_worker_fencing_and_persisted_cancel(client, account):
    run_id = enqueue(client, "体重 70 kg")
    with Session.begin() as db:
        old = claim(db,"old")
        run = db.get(Run,run_id)
        run.lease_until = now() - timedelta(seconds=1)
    with Session.begin() as db:
        new = claim(db,"new")
    with pytest.raises(Problem,match="执行权"):
        Worker(old).state()
    assert post(client,f"/runs/{run_id}/cancel",{}).json()["state"] == "cancel_requested"
    with Session.begin() as db:
        db.get(Run,run_id).lease_until = now() - timedelta(seconds=1)
    with Session.begin() as db:
        assert claim(db,"after_cancel") is None
    assert logical(client,"/runs/"+run_id)["state"] == "cancelled"
    assert not logical(client,"/metrics?metric=weight")["records"]


def test_crash_during_model_invocation_is_charged(client):
    run = enqueue(client,"请生成运动方案")
    for n in range(2):
        killed = worker_process("model_after_reserve", model=True)
        try:
            assert killed.wait(timeout=10) == 75
        finally:
            if killed.poll() is None:
                killed.kill()
        assert logical(client,"/runs/"+run)["budget"]["model_calls"] == n+1
    response = post(client,f"/runs/{run}/cancel",{})
    assert response.json()["state"] == "cancel_requested"
    normal = worker_process()
    try:
        done = wait_until(lambda: (r if (r := logical(client,"/runs/"+run))["state"] == "cancelled" else None))
        assert done["budget"]["active_seconds"] >= 3.5
        assert all(t["status"] == "interrupted" for t in done["trace"])
    finally:
        normal.terminate()
        normal.wait(timeout=5)


def test_old_event_cursor_and_message_transaction_after_process_exit(client, account):
    env = {**os.environ, "LIFECUT_TEST_FAULTS":"1", "LIFECUT_FAULT_STAGE":"message_before_commit"}
    code = """
import sys
from lifecut.contracts import ChatInput
from lifecut.core import Session
from lifecut.harness import send_message
from lifecut.repository import lock_account
with Session.begin() as db:
    send_message(db, lock_account(db,sys.argv[1]), ChatInput(text="体重 70 kg",client_message_id=sys.argv[2]),sys.argv[2])
"""
    key = uid()
    process_result = subprocess.run([sys.executable, "-c",code,account,key],env=env,check=False)
    assert process_result.returncode == 75
    with Session.begin() as db:
        assert db.scalar(select(Message)) is None and db.scalar(select(Run)) is None
    enqueue(client,"体重 70 kg",key=key)
    process()
    with Session.begin() as db:
        e = db.scalars(select(Event).order_by(Event.seq)).first()
        e.created_at = now()-timedelta(days=31)
    assert client.get(API + "/events?after_event_id=0").status_code == 409
    assert logical(client,"/bootstrap")["snapshot_cursor"] > 0


def test_model_cannot_adopt_without_human_and_foreign_reference(client, account):
    command(client,"profile.patch",{"changes":{"age":31,"activity_level":"中等","goal":"体型管理"}})
    measurements(client,[("height",170,"cm"),("weight",71,"kg")])
    draft = target(client,0,logical(client,"/bootstrap")["local_date"],1800)
    with pytest.raises(Problem) as exc:
        with Session.begin() as db:
            run_command(db,lock_account(db,account),Command(command_type="draft.adopt",target_id=draft["id"],
                        expected_version=draft["version"],payload={"base_schedule_version":0}),"model-test",origin="model")
    assert exc.value.status == 403
    owner_weight = logical(client, "/bootstrap")["metrics"]["weight"]["unspecified"]
    with Session.begin() as db:
        other = Account(username="synthetic-other-owner", password_hash="disabled")
        db.add(other)
        db.flush()
        foreign_id = other.id
    with pytest.raises(Problem) as cross_owner:
        with Session.begin() as db:
            run_command(db, lock_account(db, foreign_id),
                        Command(command_type="measurement.update", target_id=owner_weight["id"],
                                expected_version=owner_weight["version"], payload={"value": 75, "unit": "kg"}),
                        "cross-owner-test", origin="model")
    assert cross_owner.value.status == 404
    assert logical(client, "/bootstrap")["metrics"]["weight"]["unspecified"]["value"] == 71
    run = enqueue(client,"就用这个")
    process()
    assert logical(client,"/runs/"+run)["state"] == "waiting_input"
    another = enqueue(client,"体重 70 kg")
    process()
    assert logical(client,"/runs/"+another)["state"] == "succeeded"


def test_result_is_visible_to_second_session_and_event_cursor(client):
    from types import SimpleNamespace
    with TestClient(app, base_url="http://localhost:5173", headers={"Origin":"http://localhost:5173"}) as other:
        login = other.post(API+"/auth/login", json={"username":"tester","password":"synthetic-test-password"})
        assert login.status_code == 200
        after = logical(other,"/bootstrap")["snapshot_cursor"]
        item = resource(food(client))
        request = SimpleNamespace(cookies={**other.cookies})
        events = read_events(request,after)
        assert [e["type"] for e in events] == ["action.committed","resource.updated"]
        assert [e["event_id"] for e in events] == [after+1,after+2]
        assert read_events(request,events[-1]["event_id"]) == []
        assert logical(other,"/meals")["days"][-1]["meals"][0]["items"][0]["id"] == item["id"]


def test_event_transactions_allocate_in_commit_order(client, account):
    import threading
    from lifecut.repository import event
    started, release, second_locked = threading.Event(), threading.Event(), threading.Event()
    order = []
    def first():
        with Session.begin() as db:
            owner = lock_account(db,account)
            order.append(event(db,owner,"first"))
            started.set()
            assert release.wait(5)
    def second():
        with Session.begin() as db:
            started.wait(5)
            owner = lock_account(db,account)
            second_locked.set()
            order.append(event(db,owner,"second"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(first), pool.submit(second)
        assert started.wait(5) and not second_locked.wait(.15)
        assert logical(client,"/bootstrap")["snapshot_cursor"] == 0
        release.set()
        a.result(timeout=5)
        b.result(timeout=5)
    assert order == [1,2]
    assert logical(client,"/bootstrap")["snapshot_cursor"] == 2


def test_model_mixed_partial_commit_and_loop_stops(client, monkeypatch):
    from lifecut import model
    from lifecut.core import settings
    monkeypatch.setattr(type(settings),"model_ready",property(lambda _: True))
    attempts = []
    def fake(messages, timeout, *, tools=(), output=2000):
        attempts.append(messages)
        count = len([m for m in messages if m["role"] == "tool"])
        if count == 0:
            name, payload = "meal_item_create", {"meal_type":"dinner","food":"鸡蛋","quantity":1,"unit":"个",
                "nutrition":{"kcal":72,"protein":6,"carbs":1,"fat":5}}
        else:
            name, payload = "draft_create", {"kind":"workout", "effective_from":"2100-01-01",
                                           "base_schedule_version":0,"content":{"days":[]}}
        return {"role":"assistant","content":None,"tool_calls":[{"id":str(count),"type":"function",
            "function":{"name":name,"arguments":json.dumps({"payload":payload},ensure_ascii=False)}}]}, {}
    monkeypatch.setattr(model,"request",fake)
    run = enqueue(client,"记录晚饭吃了一个鸡蛋，再给我建训练方案")
    process()
    result = logical(client,"/runs/"+run)
    assert result["state"] == "failed" and result["error"]["code"] == "NO_PROGRESS"
    assert len(result["completed"]) == 1 and result["completed"][0]["command_type"] == "meal_item.create"
    assert logical(client,"/meals")["days"][-1]["item_count"] == 1
    assert logical(client,"/drafts")["items"] == []


def test_stop_during_real_process_model_call(client, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    entered, release = threading.Event(), threading.Event()
    values = {"role":"assistant","content":None,"tool_calls":[{"id":"one","function":{
        "name":"measurement_create","arguments":json.dumps({"payload":{"items":[{"metric":"weight","unit":"kg","value":71}]}})}}]}
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            entered.set()
            release.wait(5)
            body = json.dumps({"choices":[{"message":values}],"usage":{"total_tokens":17}}).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(body)
        def log_message(self,*args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    run = enqueue(client,"体重71kg")
    env = {**os.environ,"MODEL_BASE_URL":f"http://127.0.0.1:{server.server_port}",
           "MODEL_NAME":"fixture","MODEL_API_KEY":"fixture","LEASE_SECONDS":"5"}
    worker = subprocess.Popen([sys.executable,"-m","lifecut.worker"],env=env,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        assert entered.wait(6)
        assert post(client,f"/runs/{run}/cancel",{}).json()["state"] == "cancel_requested"
        release.set()
        done = wait_until(lambda: (r if (r := logical(client,"/runs/"+run))["state"] == "cancelled" else None))
        assert len(done["trace"]) == 1 and done["trace"][0]["status"] == "discarded"
        assert logical(client,"/metrics?metric=weight")["records"] == []
    finally:
        release.set()
        worker.terminate()
        worker.wait(timeout=5)
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def test_whole_meal_confirmation_checks_all_item_versions(client):
    a = resource(food(client))
    meal = logical(client,"/meals")["days"][-1]["meals"][0]
    proposal = {"items":[{"id":a["id"],"version":a["version"]}]}
    food(client,name="豆浆",quantity=1,unit="杯")
    assert command(client,"meal.delete",proposal,meal,status=409)["code"] == "VERSION_CONFLICT"
    current = logical(client,"/meals")["days"][-1]["meals"][0]
    removed = command(client,"meal.delete",{"items":[{k:r[k] for k in ("id","version")} for r in current["items"]]},current)
    assert logical(client,"/meals")["days"][-1]["item_count"] == 0
    command(client,"operation.undo",{"operation_id":removed["operation_id"]})
    assert logical(client,"/meals")["days"][-1]["item_count"] == 2


def test_move_whole_meal_updates_source_and_destination_without_copying(client):
    source = yesterday(client)
    destination = logical(client, "/bootstrap")["local_date"]
    nutrition = {"kcal": 100, "protein": 4, "carbs": 12, "fat": 4}
    egg = resource(food(client, source, nutrition=nutrition))
    soy = resource(food(client, source, "豆浆", nutrition=nutrition))
    lunch = resource(food(client, source, "米饭", meal_type="lunch", nutrition=nutrition))
    existing = resource(food(client, destination, "燕麦", nutrition=nutrition))
    original = logical(client, f"/meals?local_date={source}")["days"][0]["meals"][0]
    payload = {"local_date": destination,
               "items": [{key: item[key] for key in ("id", "version")} for item in original["items"]]}

    assert command(client, "meal.move", {**payload, "items": payload["items"][:1]}, original,
                   status=409)["code"] == "VERSION_CONFLICT"
    assert logical(client, f"/meals?local_date={source}")["days"][0]["item_count"] == 3
    key = uid()
    moved = command(client, "meal.move", payload, original, key=key)
    assert command(client, "meal.move", payload, original, key=key) == moved
    assert {item["id"] for item in moved["result"]["items"]} == {egg["id"], soy["id"]}
    assert all(item["nutrition"] == nutrition for item in moved["result"]["items"])

    old = logical(client, f"/meals?local_date={source}")["days"][0]
    new = logical(client, f"/meals?local_date={destination}")["days"][0]
    assert [meal["meal_type"] for meal in old["meals"]] == ["lunch"]
    assert old["meals"][0]["items"][0]["id"] == lunch["id"]
    assert old["totals"]["kcal"] == 100
    assert new["totals"]["kcal"] == 300
    assert {i["id"] for i in new["meals"][0]["items"]} == {egg["id"], soy["id"], existing["id"]}

    command(client, "operation.undo", {"operation_id": moved["operation_id"]})
    assert logical(client, f"/meals?local_date={source}")["days"][0]["item_count"] == 3
    assert logical(client, f"/meals?local_date={destination}")["days"][0]["item_count"] == 1


def test_chat_moves_whole_meal_without_needing_model(client, monkeypatch):
    from lifecut import model
    from lifecut.core import settings

    eggs = resource(food(client))
    milk = resource(food(client, name="牛奶"))
    monkeypatch.setattr(type(settings), "model_ready", property(lambda _: True))

    def unexpected_model_call(*args, **kwargs):
        pytest.fail("An explicit source, meal, and destination can be handled without a model")
    monkeypatch.setattr(model, "request", unexpected_model_call)

    run = enqueue(client, "把今天的早餐移到昨天")
    process()
    result = logical(client, "/runs/" + run)

    assert result["state"] == "succeeded"
    assert [action["command_type"] for action in result["completed"]] == ["meal.move"]
    target = logical(client, f"/meals?local_date={yesterday(client)}")["days"][0]
    assert {item["id"] for item in target["meals"][0]["items"]} == {eggs["id"], milk["id"]}
    assert logical(client, "/meals")["days"][-1]["meals"] == []


def test_chat_date_correction_updates_only_referenced_food_and_marks_history(client):
    enqueue(client, "早餐吃了两个鸡蛋")
    process()
    old = logical(client, "/meals")["days"][-1]["meals"][0]["items"][0]
    another = resource(food(client, name="牛奶"))
    destination = yesterday(client)
    reference = {"resource_type": "meal_item", "resource_id": old["id"], "version": old["version"]}
    run = enqueue(client, "日期记错了，改成昨天", [reference])
    process()

    assert logical(client, "/runs/" + run)["state"] == "succeeded"
    assert [item["id"] for item in logical(client, "/meals")["days"][-1]["meals"][0]["items"]] == [another["id"]]
    new = logical(client, f"/meals?local_date={destination}")["days"][0]["meals"][0]["items"][0]
    assert new["id"] == old["id"] and new["quantity"] == old["quantity"]
    cards = logical(client, "/conversation/messages")["items"][1]["cards"]
    snapshot = cards[0]["result"]["items"][0]
    assert snapshot["local_date"] == old["local_date"] and snapshot["current_local_date"] == destination
    assert snapshot["current_version"] == new["version"] and not snapshot["current_deleted"]


def test_model_cannot_copy_meal_during_date_correction(client, monkeypatch):
    from lifecut import model
    from lifecut.core import settings

    original = resource(food(client, name="牛奶"))
    monkeypatch.setattr(type(settings), "model_ready", property(lambda _: True))

    def copy_instead_of_move(messages, timeout, *, tools=(), output=2000):
        assert "meal_move" in {tool.key for tool in tools}
        assert "meal_item_create" not in {tool.key for tool in tools}
        if messages[-1]["role"] == "tool":
            return {"role": "assistant", "content": "请确认原餐次。", "tool_calls": []}, {}
        arguments = {"payload": {"food": "牛奶", "meal_type": "breakfast", "local_date": yesterday(client)}}
        return {"role": "assistant", "content": None, "tool_calls": [{
            "id": "copy", "function": {"name": "meal_item_create", "arguments": json.dumps(arguments)}}]}, {}

    monkeypatch.setattr(model, "request", copy_instead_of_move)
    run = enqueue(client, "刚才那餐日期记错了，挪到昨天")
    process()

    assert not logical(client, "/runs/" + run)["completed"]
    assert logical(client, f"/meals?local_date={yesterday(client)}")["days"][0]["meals"] == []
    assert logical(client, "/meals")["days"][-1]["meals"][0]["items"][0]["id"] == original["id"]


def test_copy_lunch_keeps_confirmed_date_and_excludes_food_only_this_time(client, monkeypatch):
    from lifecut import model
    from lifecut.core import settings

    today = date.fromisoformat(logical(client, "/bootstrap")["local_date"])
    source = today - timedelta(days=2)
    source_name = f"{source.month} 月 {source.day} 日"
    nutrition = {"kcal": 160, "protein": 20, "carbs": 10, "fat": 4}
    chicken = resource(food(client, str(source), "鸡胸肉", meal_type="lunch", nutrition=nutrition))
    fried = resource(food(client, str(source), "炸鸡柳", meal_type="lunch", nutrition=nutrition))
    dinner = resource(food(client, str(source), "米饭", meal_type="dinner", nutrition=nutrition))
    monkeypatch.setattr(type(settings), "model_ready", property(lambda _: True))

    def unexpected_model(*args, **kwargs):
        pytest.fail("An explicit copy and its clarifications should be handled without a model call")
    monkeypatch.setattr(model, "request", unexpected_model)

    run = enqueue(client, "照搬某天吃的到今天，不吃炸鸡柳")
    process()
    assert logical(client, "/runs/" + run)["state"] == "waiting_input"
    assert enqueue(client, "来源是 " + source_name) == run
    process()
    assert source.isoformat() in logical(client, "/runs/" + run)["error"]["message"]
    assert enqueue(client, "午餐") == run
    process()
    result = logical(client, "/runs/" + run)
    assert result["state"] == "succeeded", result
    copy = result["completed"][0]
    assert copy["command_type"] == "meal.copy"
    item = resource(copy)
    assert item["id"] != chicken["id"]
    assert item["nutrition"] == chicken["nutrition"] and item["quantity"] == chicken["quantity"]

    assert enqueue(client, "午餐") == run
    repeated = enqueue(client, f"照搬{source_name}的午餐到今天，不吃炸鸡柳")
    process()
    duplicate = logical(client, "/runs/" + repeated)
    assert duplicate["state"] == "succeeded" and not duplicate["completed"][0]["result"]["items"]
    original = logical(client, f"/meals?local_date={source}")["days"][0]
    assert {(r["id"], r["version"]) for m in original["meals"] for r in m["items"]} == {
        (row["id"], row["version"]) for row in (chicken, fried, dinner)}
    target = logical(client, f"/meals?local_date={today}")["days"][0]
    assert [(m["meal_type"], [r["food"] for r in m["items"]]) for m in target["meals"]] == [("lunch", ["鸡胸肉"])]
    assert not logical(client, "/memory")["items"] and not logical(client, "/bootstrap")["profile"]

    command(client, "operation.undo", {"operation_id": copy["operation_id"]})
    assert logical(client, f"/meals?local_date={today}")["days"][0]["item_count"] == 0
    assert logical(client, f"/meals?local_date={source}")["days"][0]["item_count"] == 3


def test_meal_copy_recovers_after_commit_once(client):
    source = yesterday(client)
    food(client, source, "鸡胸肉", meal_type="lunch")
    run = enqueue(client, f"今天午餐照搬{source}午餐")
    worker = worker_process("action_after_commit")
    try:
        assert worker.wait(timeout=10) == 75
    finally:
        if worker.poll() is None:
            worker.kill()
    resumed = worker_process()
    try:
        result = wait_until(lambda: (r if (r := logical(client, "/runs/" + run))["state"] == "succeeded" else None))
        assert result["attempt"] == 2
        assert [action["command_type"] for action in result["completed"]] == ["meal.copy"]
        assert logical(client, "/meals")["days"][-1]["item_count"] == 1
        assert logical(client, f"/meals?local_date={source}")["days"][0]["item_count"] == 1
    finally:
        resumed.terminate()
        resumed.wait(timeout=5)


def test_model_can_query_single_day_meal_using_local_date_or_equal_bounds(client):
    day = yesterday(client)
    other = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    food(client, day, name="牛奶")
    food(client, other, name="鸡蛋")
    boot = logical(client, "/bootstrap")
    run = enqueue(client, "昨天吃了什么？")
    with Session.begin() as db:
        token = claim(db, "test-read")
    worker = Worker(token)
    with Session.begin() as db:
        account = db.get(Account, boot["account"]["id"])
        explicit = worker.query(db, account, date.fromisoformat(day), {"section": "meals", "local_date": day})
        legacy = worker.query(db, account, date.fromisoformat(day), {"section": "meals", "start": day, "end": day})
    assert token[1] == run
    assert explicit == legacy == logical(client, f"/meals?local_date={day}")["days"]
    assert explicit[0]["item_count"] == 1


def test_same_height_in_alternate_units_preserves_history_and_next_day_bmi(client):
    older = (date.fromisoformat(yesterday(client)) - timedelta(days=1)).isoformat()
    measurements(client, [("height", 172, "cm")], older)
    current = resource(measurements(client, [("height", 175, "cm")], yesterday(client)))
    duplicate = command(client, "measurement.create", {"items": [{"metric": "height", "value": 1.75, "unit": "m"}]},
                        status=409)
    assert duplicate["code"] == "HEIGHT_ALREADY_RECORDED"
    assert yesterday(client) in duplicate["message"]
    weight = resource(measurements(client, [("weight", 70, "kg")]))
    bmi = logical(client, "/metrics?metric=bmi")["current"]
    assert bmi["id"] == weight["id"] and bmi["value"] == 22.9 and bmi["height_source"]["id"] == current["id"]
    assert [row["value"] for row in logical(client, "/metrics?metric=height")["records"]] == [175, 172]
    revised = command(client, "measurement.update", {"value": 176}, current)
    assert resource(revised)["id"] == current["id"]
    assert logical(client, "/metrics?metric=bmi")["current"]["value"] == 22.6
