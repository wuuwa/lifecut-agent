from fastapi import FastAPI, HTTPException, Response

from app.core.schemas import AgentResult, ChatRequest, UserProfile
from app.services.lifecut_service import LifeCutService
from app.services.profile_service import ProfileService

import logging
logger = logging.getLogger(__name__)


def create_app(
    service: LifeCutService,
    profile_service: ProfileService | None = None,
) -> FastAPI:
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

    if profile_service is not None:

        @app.put(
            "/v1/users/{user_id}",
            response_model=UserProfile,
        )
        def save_user_profile(
            user_id: str,
            profile: UserProfile,
        ) -> UserProfile:
            if user_id != profile.user_id:
                raise HTTPException(
                    status_code=400,
                    detail="路径 user_id 与档案 user_id 不一致",
                )

            return profile_service.save(profile)

        @app.get(
            "/v1/users/{user_id}",
            response_model=UserProfile,
        )
        def get_user_profile(
            user_id: str,
        ) -> UserProfile:
            profile = profile_service.get(user_id)

            if profile is None:
                raise HTTPException(
                    status_code=404,
                    detail="用户档案不存在",
                )

            return profile

    return app