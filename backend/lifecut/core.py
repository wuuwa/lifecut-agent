import base64
import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def now():
    return datetime.now(UTC)


def uid():
    return str(uuid.uuid4())


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def cursor_encode(number):
    return base64.urlsafe_b64encode(str(number).encode()).decode().rstrip("=")


def cursor_decode(value):
    try:
        number = int(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        if number < 0:
            raise ValueError
        return number
    except (ValueError, TypeError) as exc:
        raise Problem("VALIDATION_ERROR", "分页游标无效") from exc


class Problem(Exception):
    def __init__(self, code, message, status=422, details=None, retryable=False):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
        self.details, self.retryable = details or {}, retryable

    def payload(self, request_id=None):
        return dict(code=self.code, message=self.message, retryable=self.retryable,
                    request_id=request_id, details=self.details)


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql+psycopg://lifecut:lifecut@127.0.0.1:55432/lifecut")
    origin: str = os.getenv("APP_ORIGIN", "http://localhost:5173").rstrip("/")
    secure_cookie: bool = os.getenv("SECURE_COOKIE", "true").lower() == "true"
    model_url: str = os.getenv("MODEL_BASE_URL", "").rstrip("/")
    model_name: str = os.getenv("MODEL_NAME", "")
    model_key: str = os.getenv("MODEL_API_KEY", "")
    model_thinking: str = os.getenv("MODEL_THINKING", "")
    model_reasoning_effort: str = os.getenv("MODEL_REASONING_EFFORT", "")
    model_temperature: str = os.getenv("MODEL_TEMPERATURE", "")
    model_digest: str = os.getenv("MODEL_ARTIFACT_DIGEST", "")
    input_tokens: int = min(12000, int(os.getenv("MODEL_INPUT_TOKENS", "12000")))
    lease_seconds: int = int(os.getenv("LEASE_SECONDS", "60"))
    heartbeat_seconds: int = int(os.getenv("HEARTBEAT_SECONDS", "10"))
    model_timeout: int = int(os.getenv("MODEL_TIMEOUT", "60"))
    model_price_in: str = os.getenv("MODEL_PRICE_INPUT_PER_MILLION", "")
    model_price_out: str = os.getenv("MODEL_PRICE_OUTPUT_PER_MILLION", "")
    allow_faults: bool = os.getenv("LIFECUT_TEST_FAULTS", "") == "1"

    @property
    def model_loopback(self):
        return urlsplit(self.model_url).hostname in {"127.0.0.1", "::1", "localhost"}

    @property
    def model_ready(self):
        return bool(self.model_url and self.model_name and self.model_key)


settings = Settings()
engine = create_engine(settings.database_url, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)


def local_time(account, at=None):
    return (at or now()).astimezone(ZoneInfo(account.timezone))
