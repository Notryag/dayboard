from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import secrets
from typing import Literal, Protocol
from uuid import UUID

from pwdlib import PasswordHash
import structlog

from dayboard.app.account_recovery import token_digest
from dayboard.config import Settings
from dayboard.domain.identity import AccountIdentity


logger = structlog.get_logger(__name__)
password_hasher = PasswordHash.recommended()
_dummy_password_hash = password_hasher.hash("dayboard-invalid-password-placeholder")
_SESSION_TOKEN_PREFIX = "dbs_"


class IdentifierAlreadyRegisteredError(RuntimeError):
    pass


class InvalidCredentialsError(RuntimeError):
    pass


class AuthenticationRequiredError(RuntimeError):
    pass


class InvalidEvalTokenError(RuntimeError):
    pass


class InvalidEvalIdentityError(RuntimeError):
    pass


class AuthStore(Protocol):
    async def register_account(
        self,
        *,
        username: str,
        email: str | None,
        display_name: str | None,
        timezone: str,
        locale: str,
        password_hash: str,
        token_hash: str,
        expires_at: datetime,
    ) -> AccountIdentity: ...

    async def find_login_credentials(self, identifier: str) -> tuple[UUID, str] | None: ...

    async def create_login_session(
        self,
        user_id: UUID,
        expected_password_hash: str,
        *,
        token_hash: str,
        expires_at: datetime,
    ) -> AccountIdentity | None: ...

    async def find_session_account(
        self,
        token_hash: str,
        *,
        now: datetime,
        record_activity: bool = False,
    ) -> AccountIdentity | None: ...

    async def find_active_account(self, user_id: UUID) -> AccountIdentity | None: ...

    async def revoke_session(self, token_hash: str, *, now: datetime) -> None: ...


class AuthService:
    def __init__(self, accounts: AuthStore, settings: Settings) -> None:
        self.accounts = accounts
        self.settings = settings

    def _session_expiry(self) -> datetime:
        return datetime.now(UTC) + timedelta(seconds=self.settings.auth_session_ttl_seconds)

    async def register(
        self,
        *,
        username: str,
        password: str,
        email: str | None,
        display_name: str | None,
        locale: str,
    ) -> tuple[AccountIdentity, str]:
        hashed_password = await asyncio.to_thread(password_hasher.hash, password)
        raw_token = _SESSION_TOKEN_PREFIX + secrets.token_urlsafe(32)
        try:
            account = await self.accounts.register_account(
                username=username.strip().lower(),
                email=email.strip().lower() if email else None,
                display_name=display_name,
                timezone=self.settings.default_timezone,
                locale=locale,
                password_hash=hashed_password,
                token_hash=token_digest(raw_token),
                expires_at=self._session_expiry(),
            )
        except IdentifierAlreadyRegisteredError:
            logger.info("dayboard.auth.registration_rejected", reason="duplicate_identifier")
            raise
        logger.info("dayboard.auth.registered", user_id=str(account.user_id))
        return account, raw_token

    async def login(self, identifier: str, password: str) -> tuple[AccountIdentity, str]:
        candidate = await self.accounts.find_login_credentials(identifier.strip().lower())
        candidate_hash = candidate[1] if candidate else _dummy_password_hash
        valid = await asyncio.to_thread(password_hasher.verify, password, candidate_hash)
        if candidate is None or not valid:
            logger.info("dayboard.auth.login_rejected", reason="invalid_credentials")
            raise InvalidCredentialsError
        raw_token = _SESSION_TOKEN_PREFIX + secrets.token_urlsafe(32)
        account = await self.accounts.create_login_session(
            candidate[0],
            candidate_hash,
            token_hash=token_digest(raw_token),
            expires_at=self._session_expiry(),
        )
        if account is None:
            logger.info("dayboard.auth.login_rejected", reason="credential_changed")
            raise InvalidCredentialsError
        logger.info("dayboard.auth.login_succeeded", user_id=str(account.user_id))
        return account, raw_token

    async def authenticate(
        self,
        token: str | None,
        *,
        record_activity: bool = False,
    ) -> tuple[AccountIdentity, Literal["session_token", "eval_token"]]:
        if token is None:
            raise AuthenticationRequiredError
        digest = token_digest(token)
        configured_digest = self.settings.eval_auth_token_sha256
        eval_user_id = self.settings.eval_user_id
        if (
            configured_digest
            and eval_user_id is not None
            and secrets.compare_digest(digest, configured_digest.get_secret_value().lower())
        ):
            account = await self.accounts.find_active_account(eval_user_id)
            if account is None:
                raise InvalidEvalIdentityError
            return account, "eval_token"
        if not token.startswith(_SESSION_TOKEN_PREFIX):
            raise InvalidEvalTokenError
        account = await self.accounts.find_session_account(
            digest,
            now=datetime.now(UTC),
            record_activity=record_activity,
        )
        if account is None:
            raise AuthenticationRequiredError
        return account, "session_token"

    async def logout(self, token: str | None) -> None:
        if token and token.startswith(_SESSION_TOKEN_PREFIX):
            await self.accounts.revoke_session(token_digest(token), now=datetime.now(UTC))
        logger.info("dayboard.auth.logout_completed")
