from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import secrets
from urllib.parse import quote
from uuid import UUID

import structlog

from app.contracts.account_recovery_ports import (
    PasswordHasher,
    PasswordResetMailer,
)
from app.repositories.account_recovery_repository import AccountRecoveryRepository


logger = structlog.get_logger(__name__)


def token_digest(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class IssuedPasswordReset:
    user_id: UUID
    recipient: str
    raw_token: str


async def deliver_password_reset(
    issued: IssuedPasswordReset,
    mailer: PasswordResetMailer,
    *,
    public_web_url: str,
    ttl_seconds: int,
) -> None:
    try:
        reset_url = f"{public_web_url}/?reset_token={quote(issued.raw_token, safe='')}"
        await mailer.send_password_reset(
            recipient=issued.recipient,
            reset_url=reset_url,
            expires_minutes=max(1, ttl_seconds // 60),
        )
        logger.info("dayboard.auth.password_reset_delivered", user_id=str(issued.user_id))
    except Exception as exc:
        logger.error(
            "dayboard.auth.password_reset_delivery_failed",
            user_id=str(issued.user_id),
            error_type=type(exc).__name__,
        )


class AccountRecoveryService:
    def __init__(
        self,
        recovery: AccountRecoveryRepository,
        password_hasher: PasswordHasher,
        *,
        clock: Callable[[], datetime] = utc_now,
        token_factory: Callable[[], str] = lambda: secrets.token_urlsafe(32),
        transaction: Callable[[], AbstractAsyncContextManager[object]] = nullcontext,
    ) -> None:
        self.recovery = recovery
        self.password_hasher = password_hasher
        self.clock = clock
        self.token_factory = token_factory
        self.transaction = transaction

    async def issue_token(
        self,
        email: str,
        *,
        ttl_seconds: int,
    ) -> IssuedPasswordReset | None:
        if ttl_seconds <= 0:
            raise ValueError("Password reset TTL must be positive")
        raw_token = self.token_factory()
        if not raw_token:
            raise RuntimeError("Password reset token factory returned an empty token")
        async with self.transaction():
            recipient = await self.recovery.replace_active_token(
                email=email.strip().lower(),
                token_hash=token_digest(raw_token),
                expires_at=self.clock() + timedelta(seconds=ttl_seconds),
            )
        if recipient is None:
            return None
        return IssuedPasswordReset(
            user_id=recipient.user_id,
            recipient=recipient.email,
            raw_token=raw_token,
        )

    async def reset_password(self, token: str, new_password: str) -> bool:
        # Hash before taking database locks and for both valid and invalid tokens.
        new_password_hash = await asyncio.to_thread(self.password_hasher.hash, new_password)
        async with self.transaction():
            return await self.recovery.consume_active_token(
                token_hash=token_digest(token),
                password_hash=new_password_hash,
                used_at=self.clock(),
            )
