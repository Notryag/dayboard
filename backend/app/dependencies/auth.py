from __future__ import annotations

from typing import Annotated

import structlog
from fastapi import Depends, Request

from app.core.config import Settings, get_settings
from app.dependencies.session import SessionDep
from app.domain.identity import UserContext
from app.repositories.auth_repository import AuthRepository
from app.services.auth_service import AuthenticationRequiredError, AuthService


def _auth(session: SessionDep, settings: Annotated[Settings, Depends(get_settings)]) -> AuthService:
    return AuthService(AuthRepository(session), settings)


AuthServiceDep = Annotated[AuthService, Depends(_auth)]


def bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization")
    if authorization is None:
        return None
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token.strip():
        raise AuthenticationRequiredError
    return token.strip()


async def get_user_context(
    request: Request,
    service: AuthServiceDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> UserContext:
    if settings.auth_mode == "development":
        context = UserContext(
            user_id=settings.default_user_id,
            timezone=settings.default_timezone,
            locale=settings.default_locale,
        )
    else:
        account, authentication_kind = await service.authenticate(
            bearer_token(request), record_activity=True
        )
        context = UserContext(
            user_id=account.user_id,
            timezone=account.timezone,
            locale=account.locale,
        )
        request.state.authentication_kind = authentication_kind
    structlog.contextvars.bind_contextvars(user_id=str(context.user_id))
    return context
