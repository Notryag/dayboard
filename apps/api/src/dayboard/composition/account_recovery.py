"""Composition root for Dayboard account recovery services."""

from pwdlib import PasswordHash
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.account_recovery import AccountRecoveryService
from dayboard.db.account_recovery_repository import AccountRecoveryRepository


def build_account_recovery_service(session: AsyncSession) -> AccountRecoveryService:
    return AccountRecoveryService(AccountRecoveryRepository(session), PasswordHash.recommended())
