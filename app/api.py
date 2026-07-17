from fastapi import FastAPI, Response

from app.core.schemas import AgentResult, ChatRequest
from app.services.lifecut_service import LifeCutService

import logging
logger = logging.getLogger(__name__)


def create_app(service: LifeCutService) -> FastAPI:
    app = FastAPI(
        title="LifeCut Agent API",
        version="0.1.0"
    )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}


    @app.post("/v1/chat", response_model=AgentResult)
    def chat(
            request: ChatRequest,
            response: Response
    ) -> AgentResult:
        result = service.handle(
            task=request.task,
            user_profile=request.user_profile
        )

        if result.request_id:
            response.headers["X-Request-ID"] = result.request_id

        return result

    return app