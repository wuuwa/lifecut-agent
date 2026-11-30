import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import threading
from collections import defaultdict, deque
from datetime import date, timedelta
from time import monotonic
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from .business import Business, run_command
from .contracts import ChatInput, Command, Schema
from .core import Problem, Session, cursor_decode, cursor_encode, digest, local_time, now, settings, uid
from .harness import change_run, message_payload, queue_special, run_detail, run_payload, send_message
from .models import Account, Action, Event, LoginSession, Message, Resource, Run
from .queries import effective_memory, meal_data, meal_day_window, metric_data, metric_summary, plan_data, profile_data, reminders, review_data
from .repository import lock_account, owned, select_resources, snapshot

app = FastAPI(title="LifeCut v2", version="1.0", docs_url=None, redoc_url=None, openapi_url=None)
api = "/api/v1"
COOKIE = "lifecut_session"
IDLE, ABSOLUTE = timedelta(hours=24), timedelta(days=7)
passwords = PasswordHasher()
dummy_hash = passwords.hash(secrets.token_urlsafe(20))
log = logging.getLogger("uvicorn.error.lifecut")
login_attempts = defaultdict(deque)
login_lock = threading.Lock()


class Login(Schema):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=512)


class Retry(Schema):
    expected_run_version: int = Field(ge=1)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(db, request, *, write=False, touch=True):
    token = request.cookies.get(COOKIE)
    session = db.get(LoginSession, token_hash(token)) if token else None
    wall = now()
    if not session or wall - session.created_at >= ABSOLUTE or wall - session.last_seen >= IDLE:
        raise Problem("AUTH_REQUIRED", "请先登录 LifeCut", 401)
    if write:
        check_origin(request)
        supplied = request.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(session.csrf.encode(), supplied.encode()):
            raise Problem("FORBIDDEN", "会话验证失败，请重新加载页面", 403)
    if touch and wall - session.last_seen > timedelta(minutes=5):
        session.last_seen = wall
    return session


def check_origin(request):
    if request.headers.get("Origin") != settings.origin:
        raise Problem("FORBIDDEN", "请求来源与应用地址不一致", 403)


def key_for(request):
    key = request.headers.get("Idempotency-Key")
    if not key or len(key) > 180 or not key.isascii() or key.startswith("run:"):
        raise Problem("VALIDATION_ERROR", "请求需要有效的 Idempotency-Key")
    return key


@app.middleware("http")
async def request_context(request, call_next):
    request.state.request_id = uid()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(Problem)
def error_response(request, exc):
    if exc.status >= 409:
        log.info("request_error request_id=%s code=%s", request.state.request_id, exc.code)
    return JSONResponse({"error": exc.payload(request.state.request_id)}, status_code=exc.status)


@app.exception_handler(RequestValidationError)
def validation_error(request, exc):
    issues = [{"location": e["loc"], "type": e["type"], "message": e["msg"]} for e in exc.errors()]
    return error_response(request, Problem("VALIDATION_ERROR", "请检查输入格式", details={"issues": issues}))


@app.exception_handler(SQLAlchemyError)
def database_error(request, exc):
    log.error("database_error request_id=%s class=%s", request.state.request_id, type(exc).__name__)
    return error_response(request, Problem("DATABASE_UNAVAILABLE", "数据库暂时不可用", 503, retryable=True))


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/readyz")
def ready():
    with Session() as db:
        db.execute(text("SELECT 1 FROM accounts LIMIT 1"))
    return {"status": "ready", "model": "configured" if settings.model_ready else "unavailable"}


@app.post(api + "/auth/login")
def login(body: Login, request: Request, response: Response):
    check_origin(request)
    ip = request.client.host if request.client else "unknown"
    stamp = monotonic()
    with login_lock:
        attempts = login_attempts[ip]
        while attempts and stamp - attempts[0] > 300:
            attempts.popleft()
        if len(attempts) >= 10:
            raise Problem("RATE_LIMIT", "尝试过于频繁，请稍后再试", 429, retryable=True)
        attempts.append(stamp)
    with Session.begin() as db:
        account = db.scalar(select(Account).where(Account.username == body.username))
        try:
            valid = passwords.verify(account.password_hash if account else dummy_hash, body.password)
        except (VerificationError, InvalidHashError):
            valid = False
        if not valid or not account:
            raise Problem("AUTH_REQUIRED", "用户名或密码错误", 401)
        if passwords.check_needs_rehash(account.password_hash):
            account.password_hash = passwords.hash(body.password)
        previous = request.cookies.get(COOKIE)
        if previous:
            old = db.get(LoginSession, token_hash(previous))
            if old:
                db.delete(old)
        token, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
        db.add(LoginSession(token_hash=token_hash(token), owner_id=account.id, csrf=csrf))
        result = {"csrf_token": csrf, "username": account.username}
    with login_lock:
        login_attempts.pop(ip, None)
    response.set_cookie(COOKIE, token, max_age=int(ABSOLUTE.total_seconds()), httponly=True,
                        secure=settings.secure_cookie, samesite="lax", path="/")
    return result


@app.post(api + "/auth/logout")
def logout(request: Request, response: Response):
    with Session.begin() as db:
        session = authenticate(db, request, write=True, touch=False)
        db.delete(session)
    response.delete_cookie(COOKIE, httponly=True, secure=settings.secure_cookie, samesite="lax", path="/")
    return {"status": "signed_out"}


def read_account(db, request):
    return db.get(Account, authenticate(db, request).owner_id)


@app.get(api + "/bootstrap")
def bootstrap(request: Request):
    with Session.begin() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        session = authenticate(db, request, touch=False)
        account = db.get(Account, session.owner_id)
        today = local_time(account).date()
        active = db.scalars(select(Run).where(
            Run.owner_id == account.id, Run.state.in_(["queued", "running", "cancel_requested", "waiting_input"]))
            .order_by(Run.queue_seq)).all()
        return {"account": {"id": account.id, "username": account.username, "timezone": account.timezone},
                "csrf_token": session.csrf, "local_date": today.isoformat(),
                "profile": profile_data(db, account.id, today), "metrics": metric_summary(db, account.id),
                "plans": {k: {a: b for a, b in plan_data(db, account.id, k, today).items() if a != "history"}
                          for k in ("nutrition", "workout")}, "runs": [run_payload(r) for r in active],
                "reminders": reminders(db, account), "snapshot_cursor": account.event_seq,
                "model_available": settings.model_ready}


@app.get(api + "/conversation/messages")
def messages(request: Request, cursor: str | None = None, limit: int = Query(50, ge=1, le=100)):
    with Session.begin() as db:
        account = read_account(db, request)
        stmt = select(Message).where(Message.owner_id == account.id).order_by(Message.seq.desc()).limit(limit + 1)
        if cursor:
            stmt = stmt.where(Message.seq < cursor_decode(cursor))
        rows = list(db.scalars(stmt))
        items = [message_payload(r) for r in reversed(rows[:limit])]
        keys = {r["id"] for item in items for card in item["cards"]
                for r in card.get("result", {}).get("items", [])}
        current = {
            r.id: {"current_version": r.version, "current_deleted": bool(r.deleted_at),
                   "current_local_date": r.local_date.isoformat() if r.local_date else None}
            for r in db.scalars(select(Resource).where(Resource.owner_id == account.id, Resource.id.in_(keys)))
        } if keys else {}
        for item in items:
            item["cards"] = [
                {**card, "result": {**card["result"], "items": [
                    {**record, **current.get(record["id"], {"current_version": None, "current_deleted": True})}
                    for record in card["result"]["items"]]}} if card["type"] == "action" else card
                for card in item["cards"]]
        return {"items": items, "next_cursor": cursor_encode(rows[limit - 1].seq) if len(rows) > limit else None}


@app.post(api + "/messages", status_code=202)
def create_message(body: ChatInput, request: Request):
    key = key_for(request)
    with Session.begin() as db:
        account = lock_account(db, authenticate(db, request, write=True).owner_id)
        return send_message(db, account, body, key)


@app.get(api + "/runs/{run_id}")
def read_run(run_id: UUID, request: Request):
    with Session.begin() as db:
        owner = authenticate(db, request).owner_id
        return run_detail(db, owned(db, Run, owner, str(run_id)))


@app.post(api + "/runs/{run_id}/cancel")
def cancel_run(run_id: UUID, request: Request):
    with Session.begin() as db:
        account = lock_account(db, authenticate(db, request, write=True).owner_id)
        return change_run(db, account, run_id, "cancel", key_for(request))


@app.post(api + "/runs/{run_id}/retry")
def retry_run(run_id: UUID, body: Retry, request: Request):
    with Session.begin() as db:
        account = lock_account(db, authenticate(db, request, write=True).owner_id)
        return change_run(db, account, run_id, "retry", key_for(request), body.expected_run_version)


@app.post(api + "/commands")
def commands(body: Command, request: Request, response: Response):
    key = key_for(request)
    with Session.begin() as db:
        account = lock_account(db, authenticate(db, request, write=True).owner_id)
        out = run_command(db, account, body, key, source={"type": "button", "request_id": request.state.request_id})
        result = out["result"]
        if settings.model_ready and body.command_type in {"meal_item.create", "meal_item.update"} and "run_id" not in result:
            item = result["items"][0]
            if item["nutrition_state"] == "pending" and item["nutrition_source"] != "user_provided":
                result = {**result, **queue_special(db, account, "estimate", {"id": item["id"], "version": item["version"],
                                                                           "content_version": item["content_version"]})}
                out = {**out, "result": result}
                db.get(Action, out["action_id"]).result = out
        if body.command_type in {"review.request", "meal_item.retry_estimate"}:
            response.status_code = 202
        return out


def read_events(request, after):
    with Session.begin() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        auth = authenticate(db, request, touch=False)
        account = db.get(Account, auth.owner_id)
        cutoff = now() - timedelta(days=30)
        lowest = db.scalar(select(func.min(Event.seq)).where(Event.owner_id == auth.owner_id, Event.created_at >= cutoff))
        if after > account.event_seq or (lowest is not None and after < lowest - 1) or (
                lowest is None and after < account.event_seq):
            raise Problem("RESYNC_REQUIRED", "事件已过保留期，请重新获取快照", 409)
        rows = list(db.scalars(select(Event).where(Event.owner_id == auth.owner_id, Event.seq > after,
                                                   Event.created_at >= cutoff).order_by(Event.seq).limit(150)))
        return [{"event_id": e.seq, "run_id": e.run_id, "type": e.type,
                 "created_at": e.created_at.isoformat(), "resource_refs": e.refs, "payload": e.payload} for e in rows]


@app.get(api + "/events")
async def events(request: Request, after_event_id: int | None = Query(None, ge=0),
                 last_event_id: Annotated[str | None, Header()] = None):
    try:
        after = int(last_event_id) if last_event_id else after_event_id or 0
        if after < 0:
            raise ValueError
    except ValueError as exc:
        raise Problem("VALIDATION_ERROR", "事件游标格式无效") from exc
    batch = await asyncio.to_thread(read_events, request, after)

    async def stream():
        cursor = after
        pending = batch
        last_ping = monotonic()
        while not await request.is_disconnected():
            for item in pending:
                cursor = item["event_id"]
                yield f"id: {cursor}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
            if monotonic() - last_ping >= 12:
                yield ": heartbeat\n\n"
                last_ping = monotonic()
            if len(pending) < 150:
                await asyncio.sleep(0.55)
            try:
                pending = await asyncio.to_thread(read_events, request, cursor)
            except Problem as exc:
                yield f"event: stream_error\ndata: {json.dumps({'code': exc.code})}\n\n"
                return
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


def interval(start, end, today, default_days=7):
    start = start or today - timedelta(days=default_days - 1)
    end = end or today + timedelta(days=1)
    if not start < end or (end - start).days > 366:
        raise Problem("VALIDATION_ERROR", "请选择有效日期区间")
    return start, end


@app.get(api + "/metrics")
def metrics(request: Request, metric: str | None = None, start: date | None = None, end: date | None = None,
            side: str = "unspecified"):
    with Session.begin() as db:
        account = read_account(db, request)
        if start and end and end <= start:
            raise Problem("VALIDATION_ERROR", "起止日期无效")
        return metric_data(db, account.id, metric, side, start, end) if metric else metric_summary(db, account.id)


@app.get(api + "/meals")
def meals(request: Request, local_date: date | None = None, start: date | None = None, end: date | None = None):
    with Session.begin() as db:
        account = read_account(db, request)
        if local_date:
            start, end = meal_day_window(local_date)
        return {"days": meal_data(db, account.id, *interval(start, end, local_time(account).date()))}


@app.get(api + "/plans/current")
def plans(request: Request, kind: str = "workout", date: date | None = None):
    with Session.begin() as db:
        account = read_account(db, request)
        return plan_data(db, account.id, kind, date or local_time(account).date())


@app.get(api + "/drafts")
def drafts(request: Request):
    with Session.begin() as db:
        account = read_account(db, request)
        service = Business(db, account)
        items = []
        for row in select_resources(db, account.id, "draft"):
            content = snapshot(row)
            if content["state"] not in {"draft", "stale"}:
                continue
            schedule = service.schedule(content["kind"])
            timing = ("expired" if row.local_date < service.today else "effective_today"
                      if (row.local_date == service.today and content["kind"] == "nutrition" and
                          content["created_local_date"] < service.today.isoformat()) else None)
            stale = (content["base_schedule_version"] != (schedule.version if schedule else 0) or bool(timing) or
                     digest(service.plan_basis(content["kind"], row.local_date)[1]) != content["basis_fingerprint"])
            items.append({**content, "stale": stale, "timing": timing})
        return {"items": items}


@app.get(api + "/workouts")
def workouts(request: Request, start: date | None = None, end: date | None = None, state: str | None = None):
    with Session.begin() as db:
        account = read_account(db, request)
        today = local_time(account).date()
        start, end = interval(start, end or today + timedelta(days=14), today, 30)
        rows = select_resources(db, account.id, "workout_session", start, end)
        return {"items": [snapshot(row) for row in rows if state is None or row.data["schedule_state"] == state]}


@app.get(api + "/reviews")
def reviews(request: Request):
    with Session.begin() as db:
        return review_data(db, read_account(db, request))


@app.get(api + "/memory")
def memory(request: Request):
    with Session.begin() as db:
        account = read_account(db, request)
        return {"items": effective_memory(db, account.id, local_time(account).date(), all_states=True)}
