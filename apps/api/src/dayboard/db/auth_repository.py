from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.auth_service import IdentifierAlreadyRegisteredError
from dayboard.db.models import UserCredentialRow, UserProfileRow, UserRow, UserSessionRow
from dayboard.domain.identity import AccountIdentity


def _account_identity(user: UserRow, profile: UserProfileRow) -> AccountIdentity:
    return AccountIdentity(
        user_id=user.id,
        username=user.username,
        email=user.email,
        display_name=user.display_name,
        timezone=profile.timezone,
        locale=profile.locale,
    )


class AuthRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_session_account(
        self,
        token_hash: str,
        *,
        now: datetime,
        record_activity: bool = False,
    ) -> AccountIdentity | None:
        statement = (
            select(UserSessionRow, UserRow, UserProfileRow)
            .join(UserRow, UserRow.id == UserSessionRow.user_id)
            .join(UserProfileRow, UserProfileRow.user_id == UserRow.id)
            .where(
                UserSessionRow.token_hash == token_hash,
                UserSessionRow.revoked_at.is_(None),
                UserSessionRow.expires_at > now,
                UserRow.is_active.is_(True),
                UserRow.deleted_at.is_(None),
            )
            .limit(1)
        )
        row = (await self.session.execute(statement)).one_or_none()
        if row is None:
            return None
        user_session, user, profile = row._tuple()
        account = _account_identity(user, profile)
        if record_activity:
            user_session.last_seen_at = now
            await self.session.commit()
        return account

    async def find_active_account(self, user_id: UUID) -> AccountIdentity | None:
        statement = (
            select(UserRow, UserProfileRow)
            .join(UserProfileRow, UserProfileRow.user_id == UserRow.id)
            .where(
                UserRow.id == user_id,
                UserRow.is_active.is_(True),
                UserRow.deleted_at.is_(None),
            )
            .limit(1)
        )
        row = (await self.session.execute(statement)).one_or_none()
        account = _account_identity(*row._tuple()) if row is not None else None
        await self.session.rollback()
        return account

    async def find_login_credentials(self, identifier: str) -> tuple[UUID, str] | None:
        statement = (
            select(UserRow.id, UserCredentialRow.password_hash)
            .join(UserCredentialRow, UserCredentialRow.user_id == UserRow.id)
            .where(
                or_(UserRow.username == identifier, UserRow.email == identifier),
                UserRow.is_active.is_(True),
                UserRow.deleted_at.is_(None),
                UserCredentialRow.deleted_at.is_(None),
            )
            .limit(1)
        )
        row = (await self.session.execute(statement)).one_or_none()
        credentials = (row.id, row.password_hash) if row is not None else None
        await self.session.rollback()
        return credentials

    async def create_login_session(
        self, user_id: UUID, expected_password_hash: str, *, token_hash: str, expires_at: datetime
    ) -> AccountIdentity | None:
        account = await self._lock_login_account(user_id, expected_password_hash)
        if account is None:
            await self.session.rollback()
            return None
        self._add_session(user_id, token_hash=token_hash, expires_at=expires_at)
        await self.session.commit()
        return account

    async def _lock_login_account(
        self, user_id: UUID, expected_password_hash: str
    ) -> AccountIdentity | None:
        # Login and password reset lock the user before inspecting credentials.
        locked_user_id = await self.session.scalar(
            select(UserRow.id)
            .where(
                UserRow.id == user_id,
                UserRow.is_active.is_(True),
                UserRow.deleted_at.is_(None),
            )
            .with_for_update()
        )
        if locked_user_id is None:
            return None

        statement = (
            select(UserRow, UserProfileRow)
            .join(UserCredentialRow, UserCredentialRow.user_id == UserRow.id)
            .join(UserProfileRow, UserProfileRow.user_id == UserRow.id)
            .where(
                UserRow.id == locked_user_id,
                UserCredentialRow.deleted_at.is_(None),
                UserCredentialRow.password_hash == expected_password_hash,
            )
            .limit(1)
            .with_for_update(of=UserCredentialRow)
        )
        row = (await self.session.execute(statement)).one_or_none()
        return _account_identity(*row._tuple()) if row is not None else None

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
    ) -> AccountIdentity:
        user = UserRow(username=username, email=email, display_name=display_name)
        try:
            self.session.add(user)
            await self.session.flush()
            profile = UserProfileRow(user_id=user.id, timezone=timezone, locale=locale)
            credential = UserCredentialRow(user_id=user.id, password_hash=password_hash)
            self.session.add_all([profile, credential])
            self._add_session(user.id, token_hash=token_hash, expires_at=expires_at)
            account = _account_identity(user, profile)
            await self.session.commit()
            return account
        except IntegrityError as exc:
            await self.session.rollback()
            raise IdentifierAlreadyRegisteredError from exc

    def _add_session(self, user_id: UUID, *, token_hash: str, expires_at: datetime) -> None:
        self.session.add(
            UserSessionRow(user_id=user_id, token_hash=token_hash, expires_at=expires_at)
        )

    async def revoke_session(self, token_hash: str, *, now: datetime) -> None:
        await self.session.execute(
            update(UserSessionRow)
            .where(
                UserSessionRow.token_hash == token_hash,
                UserSessionRow.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        await self.session.commit()
