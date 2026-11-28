from sqlalchemy import select

from .core import Problem, now
from .models import Account, Action, Event, Resource


def lock_account(db, owner):
    return db.get(Account, owner, with_for_update=True, populate_existing=True)


def event(db, account, kind, *, run_id=None, refs=None, payload=None):
    account.event_seq += 1
    db.add(Event(owner_id=account.id, seq=account.event_seq, run_id=run_id,
                 type=kind, refs=refs or [], payload=payload or {}))
    return account.event_seq


def owned(db, model, owner, key):
    row = db.get(model, key)
    if not row or row.owner_id != owner:
        raise Problem("NOT_FOUND", "资源不存在", 404)
    return row


def select_resources(db, owner, kind, start=None, end=None, *, limit=None, include_deleted=False):
    stmt = select(Resource).where(Resource.owner_id == owner, Resource.kind == kind)
    if not include_deleted:
        stmt = stmt.where(Resource.deleted_at.is_(None))
    if start:
        stmt = stmt.where(Resource.local_date >= start)
    if end:
        stmt = stmt.where(Resource.local_date < end)
    stmt = stmt.order_by(Resource.local_date.desc().nulls_last(), Resource.created_at.desc(), Resource.id)
    return list(db.scalars(stmt.limit(limit) if limit else stmt))


def singleton(db, owner, kind, key):
    return db.scalar(select(Resource).where(Resource.owner_id == owner, Resource.kind == kind,
                                           Resource.natural_key == key))


def version_check(row, expected):
    if row.version != expected:
        raise Problem("VERSION_CONFLICT", "记录已有更新，请查看当前版本后重试", 409,
                      {"current": snapshot(row), "expected_version": expected})


def ref(row):
    return {"id": row.id, "version": row.version, "resource_type": row.kind}


def snapshot(row):
    return {**row.data, **ref(row), "local_date": row.local_date.isoformat() if row.local_date else None,
            "content_version": row.content_version, "created_at": row.created_at.isoformat(),
            "updated_at": row.updated_at.isoformat(), "deleted": bool(row.deleted_at)}


def new_resource(db, owner, kind, data, day=None, key=None):
    row = Resource(owner_id=owner, kind=kind, data=data, local_date=day, natural_key=key)
    db.add(row)
    db.flush()
    return row


def update(row, data=None, *, day=None, deleted=None, derived=False):
    if data is not None:
        row.data = data
    if day is not None:
        row.local_date = day
    if deleted is not None:
        row.deleted_at = now() if deleted else None
    row.version += 1
    if not derived:
        row.content_version += 1
    row.updated_at = now()


def get_resource(db, owner, kind, key, *, deleted=False):
    if key is None:
        raise Problem("VALIDATION_ERROR", "请选择操作目标")
    row = owned(db, Resource, owner, str(key))
    if row.kind != kind or (row.deleted_at and not deleted):
        raise Problem("NOT_FOUND", "资源不存在或已删除", 404)
    return row


def lookup_action(db, owner, key, fingerprint):
    row = db.scalar(select(Action).where(Action.owner_id == owner, Action.key == key))
    if row and row.fingerprint != fingerprint:
        raise Problem("IDEMPOTENCY_CONFLICT", "相同幂等键已用于另一项请求", 409)
    return row
