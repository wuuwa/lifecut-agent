"""Measure API response latency over synthetic data in a dedicated *_bench database."""
import json
import math
import platform
import time
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from sqlalchemy.engine import make_url

from .api import app, passwords
from .core import Session, local_time, settings, uid
from .models import Account, Resource


def main():
    if not (make_url(settings.database_url).database or "").endswith("_bench"):
        raise SystemExit("Use a dedicated PostgreSQL database ending in _bench")
    with Session.begin() as db:
        if db.scalar(select(Account.id).limit(1)):
            raise SystemExit("Use an empty benchmark database")
        account = Account(username="benchmark", password_hash=passwords.hash("synthetic-benchmark-password"))
        db.add(account)
        db.flush()
        today = local_time(account).date()
        data = []
        for index in range(5000):
            day = today - timedelta(days=index % 90)
            data.append({"owner_id": account.id, "kind": "measurement", "local_date": day,
                         "data": {"metric": "weight", "side": "unspecified", "value": 66 + index % 15 / 10,
                                  "unit": "kg", "source": "synthetic", "measured_at": None}})
            data.append({"owner_id": account.id, "kind": "meal_item", "local_date": day,
                         "data": {"food": "合成食物", "meal_type": "breakfast", "quantity": 1, "unit": "份",
                                  "nutrition_state": "ready", "nutrition_source": "user_provided",
                                  "nutrition": {"kcal": 160, "protein": 6, "fat": 8, "carbs": 16}}})
        db.execute(insert(Resource), data)
    routes = [("GET /bootstrap", "/api/v1/bootstrap", None),
              ("GET /metrics", "/api/v1/metrics?metric=weight&start=" + str(today - timedelta(days=29)), None),
              ("GET /meals", "/api/v1/meals?local_date=" + str(today), None),
              ("POST /commands", "/api/v1/commands", {"command_type": "measurement.create",
               "payload": {"items": [{"metric": "weight", "value": 68, "unit": "kg"}]}})]
    with TestClient(app, base_url=settings.origin, headers={"Origin": settings.origin}) as client:
        login = client.post("/api/v1/auth/login", json={"username": "benchmark", "password": "synthetic-benchmark-password"})
        login.raise_for_status()
        client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        result = {}
        for label, path, payload in routes:
            samples = []
            for index in range(35):
                started = time.perf_counter()
                response = (client.post(path, json=payload, headers={"Idempotency-Key": uid()})
                            if payload else client.get(path))
                response.raise_for_status()
                if index >= 5:
                    samples.append((time.perf_counter() - started) * 1000)
            samples.sort()
            result[label] = {"p50_ms": round(samples[14], 1), "p95_ms": round(samples[math.ceil(.95 * len(samples)) - 1], 1)}
    print(json.dumps({"environment": platform.platform(), "starting_records": 10000,
                      "samples_per_route": 30, "transport": "ASGI TestClient on local PostgreSQL; excludes external network",
                      "result": result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
