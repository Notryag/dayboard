from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import secrets

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, EmailStr, Field
from pwdlib import PasswordHash
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
import structlog

from dayboard.config import Settings, get_settings
from dayboard.api.errors import ApiProblem
from dayboard.api.rate_limit import limiter
from dayboard.db.auth_repository import AuthRepository
from dayboard.db.session import get_session
from dayboard.domain.identity import AccountIdentity, UserContext

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = structlog.get_logger(__name__)
password_hash = PasswordHash.recommended()
_dummy_password_hash = password_hash.hash("dayboard-invalid-password-placeholder")
SESSION_TOKEN_PREFIX = "dbs_"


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


def _normalized(value: str) -> str:
    return value.strip().lower()


def _token_digest(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def _bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization")
    if authorization is None:
        return None
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token.strip():
        raise ApiProblem(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="AUTHENTICATION_REQUIRED",
            message="Authentication required",
        )
    return token.strip()


async def _eval_account_for_request(
    token: str | None,
    repository: AuthRepository,
    settings: Settings,
) -> AccountIdentity | None:
    if token is None:
        return None
    configured_digest = (
        settings.eval_auth_token_sha256.get_secret_value().lower()
        if settings.eval_auth_token_sha256 is not None
        else ""
    )
    if (
        not configured_digest
        or settings.eval_user_id is None
        or not secrets.compare_digest(_token_digest(token), configured_digest)
    ):
        if token.startswith(SESSION_TOKEN_PREFIX):
            return None
        raise ApiProblem(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_EVAL_TOKEN",
            message="Invalid Eval token",
        )
    account = await repository.find_active_account(settings.eval_user_id)
    if account is None:
        raise ApiProblem(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_EVAL_IDENTITY",
            message="Eval identity is unavailable",
        )
    return account


def _account_response(account: AccountIdentity) -> AccountResponse:
    return AccountResponse(
        user_id=str(account.user_id),
        username=account.username,
        email=account.email,
        display_name=account.display_name,
        timezone=account.timezone,
        locale=account.locale,
    )


def _session_response(response: Response, account: AccountIdentity, token: str) -> AuthSessionResponse:
    response.headers["Cache-Control"] = "no-store"
    return AuthSessionResponse(**_account_response(account).model_dump(), access_token=token)


async def get_user_context(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> UserContext:
    if settings.auth_mode == "development":
        context = UserContext(
            user_id=settings.default_user_id,
            timezone=settings.default_timezone,
            locale=settings.default_locale,
        )
    else:
        repository = AuthRepository(session)
        token = _bearer_token(request)
        account = await _eval_account_for_request(token, repository, settings)
        if account is not None:
            await session.rollback()
            authentication_kind = "eval_token"
        else:
            if token:
                account = await repository.find_session_account(
                    _token_digest(token), now=datetime.now(timezone.utc), record_activity=True
                )
            if account is None:
                raise ApiProblem(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    code="AUTHENTICATION_REQUIRED",
                    message="Authentication required",
                )
            await session.commit()
            authentication_kind = "session_token"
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
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    del request
    username = _normalized(body.username)
    email = _normalized(str(body.email)) if body.email else None
    hashed_password = await asyncio.to_thread(password_hash.hash, body.password)
    repository = AuthRepository(session)
    raw_token = SESSION_TOKEN_PREFIX + secrets.token_urlsafe(32)
    try:
        account = await repository.create_account(
            username=username,
            email=email,
            display_name=body.display_name,
            timezone=settings.default_timezone,
            locale=body.locale,
            password_hash=hashed_password,
        )
        repository.create_session(
            account.user_id,
            token_hash=_token_digest(raw_token),
            expires_at=datetime.now(timezone.utc)
            + timedelta(seconds=settings.auth_session_ttl_seconds),
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        logger.info("dayboard.auth.registration_rejected", reason="duplicate_identifier")
        raise ApiProblem(
            status_code=409,
            code="IDENTIFIER_ALREADY_REGISTERED",
            message="Username or email is already registered",
        ) from exc
    logger.info("dayboard.auth.registered", user_id=str(account.user_id))
    return _session_response(response, account, raw_token)


@router.post("/login")
@limiter.limit(lambda: get_settings().rate_limit_login)
async def login(
    request: Request,
    body: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    del request
    identifier = _normalized(body.identifier)
    repository = AuthRepository(session)
    candidate = await repository.find_login_credentials(identifier)
    candidate_hash = candidate[1] if candidate else _dummy_password_hash
    await session.rollback()
    valid = await asyncio.to_thread(password_hash.verify, body.password, candidate_hash)
    if candidate is None or not valid:
        logger.info("dayboard.auth.login_rejected", reason="invalid_credentials")
        raise ApiProblem(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Invalid credentials",
        )
    account = await repository.lock_login_account(candidate[0], candidate_hash)
    if account is None:
        await session.rollback()
        logger.info("dayboard.auth.login_rejected", reason="credential_changed")
        raise ApiProblem(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="Invalid credentials",
        )
    raw_token = SESSION_TOKEN_PREFIX + secrets.token_urlsafe(32)
    repository.create_session(
        account.user_id,
        token_hash=_token_digest(raw_token),
        expires_at=datetime.now(timezone.utc)
        + timedelta(seconds=settings.auth_session_ttl_seconds),
    )
    await session.commit()
    logger.info("dayboard.auth.login_succeeded", user_id=str(account.user_id))
    return _session_response(response, account, raw_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> None:
    token = _bearer_token(request)
    if token and token.startswith(SESSION_TOKEN_PREFIX):
        await AuthRepository(session).revoke_session(
            _token_digest(token), now=datetime.now(timezone.utc)
        )
        await session.commit()
    logger.info("dayboard.auth.logout_completed")


@router.get("/me", response_model=AccountResponse)
async def me(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AccountResponse:
    repository = AuthRepository(session)
    token = _bearer_token(request)
    account = await _eval_account_for_request(token, repository, settings)
    if account is None:
        if token:
            account = await repository.find_session_account(
                _token_digest(token), now=datetime.now(timezone.utc)
            )
    if account is None:
        raise ApiProblem(
            status_code=401,
            code="AUTHENTICATION_REQUIRED",
            message="Authentication required",
        )
    return _account_response(account)
