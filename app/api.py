from fastapi import FastAPI, HTTPException, Response

from app.core.errors import CheckpointIdentityMismatch, PolicyViolationError
from app.core.schemas import AgentResult, ChatRequest, UserProfile, UserTaskRequest, CheckInRequest, ProgressReport, \
    ApprovalRequest, \
    WeeklyReviewReport, DailyLog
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

    def attach_request_id(
        response: Response,
        result: AgentResult,
    ) -> None:
        if result.request_id:
            response.headers["X-Request-ID"] = (
                result.request_id
            )

    def checkpoint_conflict(exc: CheckpointIdentityMismatch) -> HTTPException:
        return HTTPException(
            status_code=409,
            detail=f"{exc}。请使用新的 run_id 重新开始工作流。",
        )

    def approval_conflict(exc: PolicyViolationError) -> HTTPException:
        return HTTPException(
            status_code=409,
            detail=str(exc),
        )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/v1/chat", response_model=AgentResult)
    def chat(
            request: ChatRequest,
            response: Response
    ) -> AgentResult:
        try:
            if request.run_id:
                result = service.handle(
                    task=request.task,
                    user_profile=request.user_profile,
                    run_id=request.run_id,
                )
            else:
                result = service.handle(
                    task=request.task,
                    user_profile=request.user_profile,
                )
        except CheckpointIdentityMismatch as exc:
            raise checkpoint_conflict(exc) from exc

        attach_request_id(response, result)

        return result

    if profile_service is not None:

        def require_profile(user_id: str) -> UserProfile:
            profile = profile_service.get(user_id)

            if profile is None:
                raise HTTPException(
                    status_code=404,
                    detail="用户档案不存在",
                )

            return profile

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

        @app.post(
            "/v1/users/{user_id}/chat",
            response_model=AgentResult,
        )
        def user_chat(
            user_id: str,
            request: UserTaskRequest,
            response: Response,
        ) -> AgentResult:
            profile = require_profile(user_id)

            try:
                if request.run_id:
                    result = service.handle(
                        task=request.task,
                        user_profile=profile,
                        run_id=request.run_id,
                    )
                else:
                    result = service.handle(
                        task=request.task,
                        user_profile=profile,
                    )
            except CheckpointIdentityMismatch as exc:
                raise checkpoint_conflict(exc) from exc

            attach_request_id(response, result)
            return result

        @app.post(
            "/v1/users/{user_id}/checkins",
            response_model=AgentResult,
        )
        def create_checkin(
            user_id: str,
            request: CheckInRequest,
            response: Response,
        ) -> AgentResult:
            profile = require_profile(user_id)

            try:
                result = service.create_checkin(
                    text=request.text,
                    user_profile=profile,
                    run_id=request.run_id,
                )
            except CheckpointIdentityMismatch as exc:
                raise checkpoint_conflict(exc) from exc

            attach_request_id(response, result)
            return result

        @app.post(
            "/v1/users/{user_id}/runs/{run_id}/approvals/{approval_id}",
            response_model=AgentResult,
        )
        def resolve_user_run_approval(
            user_id: str,
            run_id: str,
            approval_id: str,
            request: ApprovalRequest,
            response: Response,
        ) -> AgentResult:
            profile = require_profile(user_id)

            try:
                result = service.resolve_approval(
                    run_id=run_id,
                    approval_id=approval_id,
                    decision=request.decision,
                    user_profile=profile,
                )
            except CheckpointIdentityMismatch as exc:
                raise checkpoint_conflict(exc) from exc
            except PolicyViolationError as exc:
                raise approval_conflict(exc) from exc

            attach_request_id(response, result)
            return result

        @app.get(
            "/v1/users/{user_id}/checkins",
            response_model=list[DailyLog],
        )
        def list_checkins(
            user_id: str,
        ) -> list[DailyLog]:
            require_profile(user_id)
            return service.get_daily_logs(user_id)

        @app.get(
            "/v1/users/{user_id}/progress",
            response_model=ProgressReport,
        )
        def get_progress(
            user_id: str,
        ) -> ProgressReport:
            require_profile(user_id)

            report = service.get_progress_report(user_id)

            if report is None:
                raise HTTPException(
                    status_code=404,
                    detail="尚未生成进度报告",
                )

            return report

        @app.get(
            "/v1/users/{user_id}/weekly-review",
            response_model=WeeklyReviewReport,
        )
        def get_weekly_review(
            user_id: str,
        ) -> WeeklyReviewReport:
            require_profile(user_id)

            report = service.get_weekly_review(user_id)

            if report is None:
                raise HTTPException(
                    status_code=404,
                    detail="尚未生成每周复盘",
                )

            return report



    return app
