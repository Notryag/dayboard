from typing import Annotated

from fastapi import Depends

from app.contracts.account_recovery_ports import PasswordResetMailer
from app.core.config import Settings, get_settings
from app.core.security import password_hasher
from app.dependencies.session import SessionDep
from app.integrations.email import SmtpPasswordResetMailer
from app.repositories.account_recovery_repository import AccountRecoveryRepository
from app.services.account_recovery_service import AccountRecoveryService


def _account_recovery(session: SessionDep) -> AccountRecoveryService:
    return AccountRecoveryService(
        AccountRecoveryRepository(session),
        password_hasher,
        transaction=session.begin,
    )


AccountRecoveryDep = Annotated[AccountRecoveryService, Depends(_account_recovery)]


def get_password_reset_mailer(
    settings: Annotated[Settings, Depends(get_settings)],
) -> PasswordResetMailer | None:
    if not settings.password_reset_mail_enabled:
        return None
    return SmtpPasswordResetMailer(
        host=settings.smtp_host or "",
        port=settings.smtp_port,
        username=settings.smtp_username,
        password=settings.smtp_password.get_secret_value() if settings.smtp_password else None,
        security=settings.smtp_security,
        from_address=settings.mail_from_address or "",
        from_name=settings.mail_from_name,
    )
