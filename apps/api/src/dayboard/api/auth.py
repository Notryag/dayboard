from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
import structlog

from dayboard.api.rate_limit import limiter
from dayboard.app.auth_service import AuthenticationRequiredError
from dayboard.composition.http import AuthServiceDep
from dayboard.config import Settings, get_settings
from dayboard.domain.identity import AccountIdentity, UserContext

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=10, max_length=128)
    email: EmailStr | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    locale: str = Field(default="zh-CN", max_length=32)


class LoginRequest(BaseModel):
    identifier: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class AccountResponse(BaseModel):
    user_id: str
    username: str
    email: str | None
    display_name: str | None
    timezone: str
    locale: str


class AuthSessionResponse(AccountResponse):
    access_token: str


def _bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization")
    if authorization is None:
        return None
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token.strip():
        raise AuthenticationRequiredError
    return token.strip()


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


async def get_user_context(
    request: Request,
    service: AuthServiceDep,
    settings: Settings = Depends(get_settings),
) -> UserContext:
    if settings.auth_mode == "development":
        context = UserContext(
            user_id=settings.default_user_id,
            timezone=settings.default_timezone,
            locale=settings.default_locale,
        )
    else:
        account, authentication_kind = await service.authenticate(
            _bearer_token(request), record_activity=True
        )
        context = UserContext(
            user_id=account.user_id,
            timezone=account.timezone,
            locale=account.locale,
        )
        request.state.authentication_kind = authentication_kind
    structlog.contextvars.bind_contextvars(user_id=str(context.user_id))
    return context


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
    await service.logout(_bearer_token(request))


@router.get("/me", response_model=AccountResponse)
async def me(request: Request, service: AuthServiceDep) -> AccountResponse:
    account, _ = await service.authenticate(_bearer_token(request))
    return _account_response(account)
