from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .core import now, uid


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSONB, list: JSONB}


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=uid)
    username: Mapped[str] = mapped_column(String(120), unique=True)
    password_hash: Mapped[str]
    timezone: Mapped[str] = mapped_column(default="Asia/Shanghai")
    event_seq: Mapped[int] = mapped_column(BigInteger, default=0)
    message_seq: Mapped[int] = mapped_column(BigInteger, default=0)
    active_run_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    csrf: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=now)
    last_seen: Mapped[datetime] = mapped_column(default=now)


class Resource(Base):
    __tablename__ = "resources"
    __table_args__ = (
        UniqueConstraint("owner_id", "kind", "natural_key"),
        Index("ix_resources_owner_kind_date", "owner_id", "kind", "local_date"),
    )
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    kind: Mapped[str] = mapped_column(String(40))
    natural_key: Mapped[str | None]
    local_date: Mapped[date | None] = mapped_column(Date)
    version: Mapped[int] = mapped_column(default=1)
    content_version: Mapped[int] = mapped_column(default=1)
    data: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)
    deleted_at: Mapped[datetime | None]


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (Index("ix_runs_queue", "state", "queue_seq"),)
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    queue_seq: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(24), default="queued")
    version: Mapped[int] = mapped_column(default=1)
    task_date: Mapped[date] = mapped_column(Date)
    context: Mapped[dict] = mapped_column(default=dict)
    checkpoint: Mapped[list] = mapped_column(default=list)
    attempt: Mapped[int] = mapped_column(default=0)
    generation: Mapped[int] = mapped_column(default=0)
    lease_owner: Mapped[str | None]
    lease_until: Mapped[datetime | None]
    accounted_at: Mapped[datetime | None]
    active_seconds: Mapped[float] = mapped_column(default=0)
    model_calls: Mapped[int] = mapped_column(default=0)
    tool_calls: Mapped[int] = mapped_column(default=0)
    error: Mapped[dict | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("owner_id", "client_message_id"), UniqueConstraint("owner_id", "seq"))
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    seq: Mapped[int] = mapped_column(BigInteger)
    role: Mapped[str] = mapped_column(String(12))
    text: Mapped[str]
    client_message_id: Mapped[str | None]
    fingerprint: Mapped[str | None]
    references: Mapped[list] = mapped_column(default=list)
    cards: Mapped[list] = mapped_column(default=list)
    received_at: Mapped[datetime] = mapped_column(default=now)
    local_date: Mapped[date] = mapped_column(Date)


class Attempt(Base):
    __tablename__ = "attempts"
    __table_args__ = (UniqueConstraint("run_id", "number"),)
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=uid)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    number: Mapped[int]
    reason: Mapped[str]
    worker: Mapped[str]
    started_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None]
    outcome: Mapped[str | None]


class Invocation(Base):
    __tablename__ = "invocations"
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=uid)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    generation: Mapped[int]
    kind: Mapped[str]
    name: Mapped[str]
    config_version: Mapped[str]
    started_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None]
    outcome: Mapped[str | None]
    usage: Mapped[dict | None]


class Action(Base):
    __tablename__ = "actions"
    __table_args__ = (UniqueConstraint("owner_id", "key"),)
    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=uid)
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), index=True)
    key: Mapped[str]
    fingerprint: Mapped[str]
    command: Mapped[str]
    result: Mapped[dict] = mapped_column(default=dict)
    changes: Mapped[list] = mapped_column(default=list)
    source: Mapped[dict] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Event(Base):
    __tablename__ = "events"
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False))
    type: Mapped[str]
    refs: Mapped[list] = mapped_column(default=list)
    payload: Mapped[dict] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=now, index=True)
