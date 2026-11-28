import os
import subprocess
import sys

import pytest

TEST_URL = os.getenv("LIFECUT_TEST_DATABASE_URL")
if TEST_URL:
    from sqlalchemy.engine import make_url
    if not (make_url(TEST_URL).database or "").endswith("_test"):
        raise RuntimeError("Integration tests require an isolated *_test database")
    os.environ.update(DATABASE_URL=TEST_URL, APP_ORIGIN="http://localhost:5173", SECURE_COOKIE="false",
                      LEASE_SECONDS="2", HEARTBEAT_SECONDS="1",
                      MODEL_BASE_URL="", MODEL_NAME="", MODEL_API_KEY="")

from fastapi.testclient import TestClient
from sqlalchemy import text

from lifecut.api import Account, app, passwords
from lifecut.core import Session


@pytest.fixture(scope="session", autouse=True)
def database():
    if not TEST_URL:
        pytest.skip("Set LIFECUT_TEST_DATABASE_URL to an isolated PostgreSQL database ending in _test")
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)


@pytest.fixture
def account():
    with Session.begin() as db:
        db.execute(text("TRUNCATE accounts CASCADE"))
        row = Account(username="tester", password_hash=passwords.hash("synthetic-test-password"))
        db.add(row)
        db.flush()
        return row.id


@pytest.fixture
def client(account):
    with TestClient(app, base_url="http://localhost:5173", headers={"Origin": "http://localhost:5173"}) as client:
        result = client.post("/api/v1/auth/login", json={"username": "tester", "password": "synthetic-test-password"})
        assert result.status_code == 200, result.text
        client.headers["X-CSRF-Token"] = result.json()["csrf_token"]
        yield client
