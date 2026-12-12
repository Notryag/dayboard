from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.errors import IdentifierAlreadyRegisteredError
from app.domain.identity import AccountIdentity
from app.models.identity import UserRow

_ACCOUNT_FIELDS = (
    UserRow.id.label("user_id"),
    UserRow.username,
    UserRow.email,
    UserRow.display_name,
    UserRow.timezone,
    UserRow.locale,
)
_ACTIVE = (UserRow.is_active.is_(True), UserRow.deleted_at.is_(None))


class AuthRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_session_account(
        self, token_hash: str, *, now: datetime
    ) -> AccountIdentity | None:
        statement = select(*_ACCOUNT_FIELDS).where(
            *_ACTIVE, UserRow.token_hash == token_hash, UserRow.token_expires_at > now
        )
        row = (await self.session.execute(statement)).mappings().one_or_none()
        await self.session.rollback()
        return AccountIdentity(**row) if row else None

    async def find_active_account(self, user_id: UUID) -> AccountIdentity | None:
        statement = select(*_ACCOUNT_FIELDS).where(*_ACTIVE, UserRow.id == user_id)
        row = (await self.session.execute(statement)).mappings().one_or_none()
        await self.session.rollback()
        return AccountIdentity(**row) if row else None

    async def find_login_credentials(self, identifier: str) -> tuple[UUID, str] | None:
        statement = (
            select(UserRow.id, UserRow.password_hash)
            .where(*_ACTIVE, or_(UserRow.username == identifier, UserRow.email == identifier))
            .limit(1)
        )
        row = (await self.session.execute(statement)).one_or_none()
        await self.session.rollback()
        return (row.id, row.password_hash) if row else None

    async def create_login_session(
        self, user_id: UUID, expected_password_hash: str, *, token_hash: str, expires_at: datetime
    ) -> AccountIdentity | None:
        # Recheck the credential snapshot after password verification outside the transaction.
        statement = (
            update(UserRow)
            .where(*_ACTIVE, UserRow.id == user_id, UserRow.password_hash == expected_password_hash)
            .values(token_hash=token_hash, token_expires_at=expires_at)
            .returning(*_ACCOUNT_FIELDS)
        )
        row = (await self.session.execute(statement)).mappings().one_or_none()
        await self.session.commit()
        return AccountIdentity(**row) if row else None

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
        statement = (
            insert(UserRow)
            .values(
                username=username,
                email=email,
                display_name=display_name,
                timezone=timezone,
                locale=locale,
                password_hash=password_hash,
                token_hash=token_hash,
                token_expires_at=expires_at,
            )
            .returning(*_ACCOUNT_FIELDS)
        )
        try:
            row = (await self.session.execute(statement)).mappings().one()
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise IdentifierAlreadyRegisteredError from exc
        return AccountIdentity(**row)

    async def revoke_session(self, token_hash: str) -> None:
        await self.session.execute(
            update(UserRow)
            .where(UserRow.token_hash == token_hash)
            .values(token_hash=None, token_expires_at=None)
        )
        await self.session.commit()
