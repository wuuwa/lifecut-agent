import logging
import os
from datetime import timedelta

from sqlalchemy import func, select

from . import local_intents
from .core import Problem, digest, local_time, now, settings, uid
from .models import Account, Action, Attempt, Invocation, Message, Run
from .repository import event, lock_account, lookup_action, new_resource, owned, singleton, update

log = logging.getLogger("lifecut")
MAX_MODEL, MAX_TOOLS, MAX_SECONDS = 12, 24, 240
ACTIVE = {"running", "cancel_requested"}
TERMINAL = {"cancelled", "succeeded", "failed"}


def fault(stage):
    if settings.allow_faults and os.getenv("LIFECUT_FAULT_STAGE") == stage:
        os._exit(75)


def run_payload(run):
    return {"id": run.id, "state": run.state, "version": run.version, "attempt": run.attempt,
            "budget": {"model_calls": run.model_calls, "max_model_calls": MAX_MODEL,
                       "tool_calls": run.tool_calls, "max_tool_calls": MAX_TOOLS,
                       "active_seconds": round(run.active_seconds, 2), "max_active_seconds": MAX_SECONDS},
            "error": run.error, "updated_at": run.updated_at.isoformat()}


def message_payload(msg):
    return {"id": msg.id, "seq": msg.seq, "run_id": msg.run_id, "role": msg.role, "text": msg.text,
            "references": msg.references, "cards": msg.cards, "received_at": msg.received_at.isoformat(),
            "local_date": msg.local_date.isoformat()}


def touch(db, account, run, state=None):
    if state:
        run.state = state
    run.version += 1
    run.updated_at = now()
    return event(db, account, "run.updated", run_id=run.id, payload=run_payload(run))


def send_message(db, account, body, key):
    data = body.model_dump(mode="json")
    fingerprint = digest(data)
    existing = lookup_action(db, account.id, key, fingerprint)
    if existing:
        return existing.result
    client_id = str(body.client_message_id)
    message = db.scalar(select(Message).where(Message.owner_id == account.id,
                                              Message.client_message_id == client_id))
    if message:
        if message.fingerprint != fingerprint:
            raise Problem("IDEMPOTENCY_CONFLICT", "同一消息 ID 的内容或引用已变化", 409)
        result = {"message_id": message.id, "run_id": message.run_id}
        db.add(Action(owner_id=account.id, key=key, fingerprint=fingerprint, command="message.send", result=result))
        return result
    from .repository import get_resource, version_check
    for reference in body.references:
        row = get_resource(db, account.id, reference.resource_type, reference.resource_id)
        version_check(row, reference.version)
    reply_to = body.reply_to_run_id
    if not reply_to and not body.references and local_intents.is_meal_copy_reply(body.text):
        latest = db.scalar(select(Message).where(Message.owner_id == account.id)
                           .order_by(Message.seq.desc()).limit(1))
        if latest:
            previous_run = db.get(Run, latest.run_id)
            if previous_run and previous_run.context.get("meal_copy"):
                if previous_run.state == "waiting_input" and latest.role == "assistant":
                    reply_to = previous_run.id
                elif previous_run.state in {"queued", "running", "succeeded"}:
                    previous = db.scalar(select(Message).where(Message.run_id == previous_run.id,
                                         Message.role == "user").order_by(Message.seq.desc()).limit(1))
                    if previous and previous.text == body.text and not previous.references:
                        result = {"message_id": previous.id, "run_id": previous_run.id}
                        db.add(Action(owner_id=account.id, key=key, fingerprint=fingerprint,
                                      command="message.send", result=result))
                        return result
    at = now()
    day = local_time(account, at).date()
    account.message_seq += 1
    if reply_to:
        run = owned(db, Run, account.id, str(reply_to))
        if run.state != "waiting_input":
            raise Problem("VERSION_CONFLICT", "该任务当前没有等待补充", 409)
        run.queue_seq = account.message_seq
        run.context = {**run.context, "next_reason": "user_input"}
        # A previously completed task segment is preserved in the action ledger.
        run.checkpoint = []
        run.error = None
    else:
        run = Run(owner_id=account.id, queue_seq=account.message_seq, task_date=day, state="queued",
                  context={"kind": "message", "next_reason": "initial"})
        db.add(run)
        db.flush()
    message = Message(owner_id=account.id, run_id=run.id, seq=account.message_seq, role="user",
                      text=body.text, references=data["references"], local_date=day, received_at=at,
                      client_message_id=client_id, fingerprint=fingerprint)
    db.add(message)
    db.flush()
    fault("message_before_commit")
    event(db, account, "message.created", run_id=run.id, payload={"message_id": message.id})
    touch(db, account, run, "queued")
    result = {"message_id": message.id, "run_id": run.id}
    db.add(Action(owner_id=account.id, key=key, fingerprint=fingerprint, command="message.send", result=result))
    return result


def queue_special(db, account, kind, data):
    account.message_seq += 1
    run = Run(owner_id=account.id, queue_seq=account.message_seq, task_date=local_time(account).date(),
              state="queued", context={"kind": kind, "input": data, "next_reason": "initial"})
    db.add(run)
    db.flush()
    touch(db, account, run)
    return {"run_id": run.id, "run_state": run.state}


def actions_for(db, run):
    return list(db.scalars(select(Action).where(Action.owner_id == run.owner_id, Action.run_id == run.id)
                           .order_by(Action.created_at, Action.id)))


def completed(db, run):
    return [action.result for action in actions_for(db, run)]


def run_detail(db, run):
    attempts = db.scalars(select(Attempt).where(Attempt.run_id == run.id).order_by(Attempt.number))
    invocations = db.scalars(select(Invocation).where(Invocation.run_id == run.id).order_by(Invocation.started_at))
    trace = []
    for item in invocations:
        record = {"id": item.id, "kind": item.kind, "name": item.name, "config_version": item.config_version,
                  "status": item.outcome or "running", "usage": item.usage,
                  "elapsed_ms": int((item.finished_at - item.started_at).total_seconds() * 1000)
                  if item.finished_at else None}
        if item.usage and settings.model_price_in and settings.model_price_out:
            try:
                record["estimated_cost"] = (item.usage["prompt_tokens"] * float(settings.model_price_in) +
                                            item.usage["completion_tokens"] * float(settings.model_price_out)) / 1e6
            except (ValueError, KeyError, TypeError):
                pass
        trace.append(record)
    return {**run_payload(run), "completed": completed(db, run), "trace": trace,
            "attempts": [{"number": item.number, "reason": item.reason, "outcome": item.outcome,
                          "started_at": item.started_at.isoformat()} for item in attempts],
            "remaining": [run.error] if run.error else []}


def check_budget(run, kind=None):
    if (run.active_seconds >= MAX_SECONDS or (kind == "model" and run.model_calls >= MAX_MODEL) or
            (kind == "tool" and run.tool_calls >= MAX_TOOLS)):
        raise Problem("BUDGET_EXCEEDED", "任务执行预算已用完，请根据已完成项发起新任务")


def account_time(run, end=None):
    if run.accounted_at:
        end = min(end or now(), run.lease_until or now())
        run.active_seconds += max((end - run.accounted_at).total_seconds(), 0)
        run.accounted_at = end


def terminate_attempt(db, run, outcome):
    item = db.scalar(select(Attempt).where(Attempt.run_id == run.id, Attempt.number == run.attempt))
    if item and item.finished_at is None:
        item.finished_at, item.outcome = now(), outcome


def refresh_summary(db, account):
    cursor = max(0, account.message_seq - 14)
    summary = singleton(db, account.id, "conversation_summary", "main")
    previous = summary.data["last_seq"] if summary else 0
    if cursor - previous < 8:
        return
    messages = list(db.scalars(select(Message).where(Message.owner_id == account.id, Message.role == "assistant",
                                  Message.seq > previous, Message.seq <= cursor).order_by(Message.seq)))
    entries = list(summary.data["entries"]) if summary else []
    for message in messages:
        operations = [card["command_type"] for card in message.cards if card["type"] == "action"]
        status = next((card["state"] for card in message.cards if card["type"] == "task"), "succeeded")
        entries.append({"date": message.local_date.isoformat(), "status": status, "operations": operations})
    data = {"last_seq": cursor, "generated_at": now().isoformat(), "entries": entries[-18:]}
    if summary:
        update(summary, data)
    else:
        new_resource(db, account.id, "conversation_summary", data, key="main")


def finish(db, account, run, state, text, error=None, cards=None):
    account_time(run)
    if account.active_run_id == run.id:
        account.active_run_id = None
    run.lease_until = run.lease_owner = run.accounted_at = None
    run.error = error
    terminate_attempt(db, run, state)
    actions = completed(db, run)
    account.message_seq += 1
    result_cards = [{"type": "action", **item} for item in actions]
    if state != "succeeded" or (error is not None):
        result_cards.append({"type": "task", "state": state, "run_id": run.id, "error": error})
    msg = Message(owner_id=account.id, run_id=run.id, seq=account.message_seq, role="assistant",
                  text=text, local_date=local_time(account).date(), cards=result_cards + (cards or []))
    db.add(msg)
    db.flush()
    touch(db, account, run, state)
    event(db, account, "assistant.finalized", run_id=run.id, payload={"message_id": msg.id})
    refresh_summary(db, account)


def change_run(db, account, run_id, operation, key, expected=None):
    fingerprint = digest([str(run_id), operation, expected])
    existing = lookup_action(db, account.id, key, fingerprint)
    if existing:
        return existing.result
    run = owned(db, Run, account.id, str(run_id))
    if operation == "cancel":
        if run.state in {"queued", "waiting_input"}:
            finish(db, account, run, "cancelled", "任务已停止。已提交的操作见下方卡片。")
        elif run.state == "running":
            touch(db, account, run, "cancel_requested")
            fault("cancel_before_commit")
    elif operation == "retry":
        if run.state != "failed" or run.version != expected or not (run.error or {}).get("retryable"):
            raise Problem("VERSION_CONFLICT", "任务状态或版本不允许重试", 409)
        for kind in ("model", "tool"):
            check_budget(run, kind)
        account.message_seq += 1
        run.queue_seq = account.message_seq
        run.context = {**run.context, "next_reason": "explicit_retry"}
        if run.checkpoint and run.checkpoint[-1]["role"] == "assistant" and not run.checkpoint[-1].get("tool_calls"):
            run.checkpoint = run.checkpoint[:-1]
        run.error = None
        touch(db, account, run, "queued")
    result = {**run_payload(run), "completed": completed(db, run)}
    db.add(Action(owner_id=account.id, key=key, fingerprint=fingerprint, command="run." + operation, result=result))
    return result


def claim(db, worker, *, owner_id=None):
    owners_query = select(Account.id).order_by(Account.id)
    if owner_id:
        owners_query = owners_query.where(Account.id == owner_id)
    owners = db.scalars(owners_query).all()
    for owner in owners:
        account = db.scalar(select(Account).where(Account.id == owner).with_for_update(skip_locked=True))
        if not account:
            continue
        if account.active_run_id:
            old = db.get(Run, account.active_run_id)
            if old and old.state in ACTIVE and old.lease_until and old.lease_until > now():
                continue
            if old and old.state in ACTIVE:
                account_time(old, old.lease_until)
                for item in db.scalars(select(Invocation).where(Invocation.run_id == old.id,
                                                                 Invocation.finished_at.is_(None))):
                    item.finished_at, item.outcome = old.lease_until, "interrupted"
                if old.state == "cancel_requested":
                    finish(db, account, old, "cancelled", "已恢复任务状态并停止，已提交项保留。")
                else:
                    terminate_attempt(db, old, "lease_expired")
                    old.lease_owner = old.lease_until = old.accounted_at = None
                    old.context = {**old.context, "next_reason": "lease_expired"}
                    touch(db, account, old, "queued")
                    log.info("lease_expired run_id=%s attempt=%s", old.id, old.attempt)
            account.active_run_id = None
        run = db.scalar(select(Run).where(Run.owner_id == account.id, Run.state == "queued")
                        .order_by(Run.queue_seq, Run.created_at).limit(1).with_for_update(skip_locked=True))
        if not run:
            continue
        run.attempt += 1
        run.generation += 1
        run.lease_owner, run.accounted_at = worker, now()
        run.lease_until = run.accounted_at + timedelta(seconds=settings.lease_seconds)
        account.active_run_id = run.id
        db.add(Attempt(run_id=run.id, number=run.attempt, worker=worker,
                       reason=run.context.get("next_reason", "initial")))
        touch(db, account, run, "running")
        return account.id, run.id, run.generation, worker
    return None


def live(db, token, *, allow_cancel=False):
    owner, run_id, generation, worker = token
    account = lock_account(db, owner)
    run = db.get(Run, run_id)
    if (not run or account.active_run_id != run_id or run.generation != generation or run.lease_owner != worker
            or not run.lease_until or run.lease_until <= now() or run.state not in ACTIVE):
        raise Problem("LEASE_LOST", "任务执行权已失效", 409)
    if run.state == "cancel_requested" and not allow_cancel:
        raise Problem("CANCEL_REQUESTED", "用户已请求停止", 409)
    account_time(run)
    return account, run


def reserve(db, token, kind, name, config_version):
    account, run = live(db, token)
    check_budget(run, kind)
    if kind == "model":
        run.model_calls += 1
    else:
        run.tool_calls += 1
    item = Invocation(id=uid(), run_id=run.id, generation=run.generation,
                      kind=kind, name=name, config_version=config_version)
    db.add(item)
    return item.id, max(0.05, min(settings.model_timeout, MAX_SECONDS - run.active_seconds))
