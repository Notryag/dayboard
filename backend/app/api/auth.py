from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from app.api.rate_limit import limiter
from app.core.config import get_settings
from app.dependencies.auth import bearer_token
from app.dependencies.common import AuthServiceDep
from app.domain.identity import AccountIdentity
from app.schemas.auth import AccountResponse, AuthSessionResponse, LoginRequest, RegisterRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _account_response(account: AccountIdentity) -> AccountResponse:
    return AccountResponse(
        user_id=str(account.user_id),
        username=account.username,
        email=account.email,
        display_name=account.display_name,
        timezone=account.timezone,
        locale=account.locale,
    )


def _session_response(
    response: Response, account: AccountIdentity, token: str
) -> AuthSessionResponse:
    response.headers["Cache-Control"] = "no-store"
    return AuthSessionResponse(**_account_response(account).model_dump(), access_token=token)


@router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit(lambda: get_settings().rate_limit_registration)
async def register(
    request: Request,
    body: RegisterRequest,
    response: Response,
    service: AuthServiceDep,
) -> AuthSessionResponse:
    del request
    account, token = await service.register(
        username=body.username,
        password=body.password,
        email=str(body.email) if body.email else None,
        display_name=body.display_name,
        locale=body.locale,
    )
    return _session_response(response, account, token)


@router.post("/login")
@limiter.limit(lambda: get_settings().rate_limit_login)
async def login(
    request: Request,
    body: LoginRequest,
    response: Response,
    service: AuthServiceDep,
) -> AuthSessionResponse:
    del request
    account, token = await service.login(body.identifier, body.password)
    return _session_response(response, account, token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, service: AuthServiceDep) -> None:
    await service.logout(bearer_token(request))


@router.get("/me", response_model=AccountResponse)
async def me(request: Request, service: AuthServiceDep) -> AccountResponse:
    account, _ = await service.authenticate(bearer_token(request))
    return _account_response(account)
