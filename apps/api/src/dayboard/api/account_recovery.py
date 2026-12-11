from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, Request, status
from pydantic import BaseModel, EmailStr, Field
import structlog

from dayboard.api.errors import ApiProblem
from dayboard.api.rate_limit import limiter
from dayboard.app.account_recovery import deliver_password_reset
from dayboard.app.account_recovery_ports import PasswordResetMailer
from dayboard.composition.http import AccountRecoveryDep, get_password_reset_mailer
from dayboard.config import Settings, get_settings


router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = structlog.get_logger(__name__)


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=32, max_length=512)
    password: str = Field(min_length=10, max_length=128)


class PasswordResetRequestResponse(BaseModel):
    message: str


class AuthCapabilitiesResponse(BaseModel):
    password_reset_available: bool


@router.get("/capabilities", response_model=AuthCapabilitiesResponse)
async def auth_capabilities(
    settings: Settings = Depends(get_settings),
) -> AuthCapabilitiesResponse:
    return AuthCapabilitiesResponse(password_reset_available=settings.password_reset_mail_enabled)


@router.post(
    "/password-reset/request",
    response_model=PasswordResetRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(lambda: get_settings().rate_limit_password_reset_request)
async def request_password_reset(
    request: Request,
    body: PasswordResetRequest,
    background_tasks: BackgroundTasks,
    service: AccountRecoveryDep,
    settings: Settings = Depends(get_settings),
    mailer: PasswordResetMailer | None = Depends(get_password_reset_mailer),
) -> PasswordResetRequestResponse:
    del request
    generic = PasswordResetRequestResponse(
        message="If the account exists, a password reset email has been sent"
    )
    if mailer is None:
        logger.warning("dayboard.auth.password_reset_mail_unavailable")
        raise ApiProblem(
            status_code=503,
            code="PASSWORD_RESET_UNAVAILABLE",
            message="Password reset email is not configured",
        )

    issued = await service.issue_token(
        str(body.email),
        ttl_seconds=settings.password_reset_ttl_seconds,
    )
    if issued is None:
        logger.info("dayboard.auth.password_reset_requested", account_found=False)
        return generic

    background_tasks.add_task(
        deliver_password_reset,
        issued,
        mailer,
        public_web_url=settings.public_web_url,
        ttl_seconds=settings.password_reset_ttl_seconds,
    )
    logger.info(
        "dayboard.auth.password_reset_requested",
        account_found=True,
        user_id=str(issued.user_id),
    )
    return generic


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(lambda: get_settings().rate_limit_password_reset)
async def confirm_password_reset(
    request: Request,
    body: PasswordResetConfirmRequest,
    service: AccountRecoveryDep,
) -> None:
    del request
    if not await service.reset_password(body.token, body.password):
        raise ApiProblem(
            status_code=400,
            code="PASSWORD_RESET_TOKEN_INVALID",
            message="Password reset link is invalid or expired",
        )
    logger.info("dayboard.auth.password_reset_completed")
