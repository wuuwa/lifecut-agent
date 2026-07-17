from uuid import uuid4

from fastapi.testclient import TestClient

from app.api import create_app
from app.core.schemas import AgentResult

class FakeLifeCutService:
    def handle(self, task, user_profile, request_id=None):
        rid = request_id or str(uuid4())

        return AgentResult(
            agent_name="supervisor_agent",
            success=True,
            message=f"received: {task}",
            data={"user_id": user_profile.user_id},
            request_id=rid,
        )

app = create_app(FakeLifeCutService())
client = TestClient(app)

def test_health_check():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

def test_rejects_empty_task():
    response = client.post(
        "/v1/chat",
        json={
            "task": "",
            "user_profile": {"user_id": "TEST_USER"},
        },
    )

    assert response.status_code == 422

def test_response_contains_matching_request_id():
    response = client.post(
        "/v1/chat",
        json={
            "task": "记录今天早餐",
            "user_profile": {"user_id": "TEST_USER"},
        },
    )

    body_request_id = response.json()["request_id"]

    assert response.status_code == 200
    assert body_request_id
    assert response.headers["X-Request-ID"] == body_request_id