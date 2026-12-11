"""Bind request-scoped services to their concrete stores."""

from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.account_recovery_ports import PasswordResetMailer
from app.core.config import Settings, get_settings
from app.core.security import password_hasher
from app.db.run_unit_of_work import SqlAlchemyRunUnitOfWork
from app.db.session import get_session, ping_database
from app.dependencies.commands import build_command_service
from app.dependencies.conversation_and_runs import build_conversation_service, build_run_service
from app.dependencies.reminders import build_reminder_service
from app.dependencies.scheduling import build_scheduling_service
from app.integrations.audio_probe import PyavAudioMetadataProbe
from app.integrations.email import SmtpPasswordResetMailer
from app.repositories.account_recovery_repository import AccountRecoveryRepository
from app.repositories.auth_repository import AuthRepository
from app.repositories.voice_repositories import VoiceTranscriptRepository
from app.services.account_recovery import AccountRecoveryService
from app.services.auth_service import AuthService
from app.services.commands import CommandService
from app.services.conversation_service import ConversationService
from app.services.reminders import ReminderService
from app.services.run_execution_coordinator import RunExecutionCoordinator
from app.services.run_service import AgentRunService
from app.services.scheduling import SchedulingService
from app.services.voice import VoiceTranscriptionService

SessionDep = Annotated[AsyncSession, Depends(get_session)]
AUDIO_METADATA_PROBE = PyavAudioMetadataProbe()


async def get_write_session(session: SessionDep) -> AsyncIterator[AsyncSession]:
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise


# Surface commit failures before FastAPI sends a successful response.
WriteSessionDep = Annotated[AsyncSession, Depends(get_write_session, scope="function")]


def _auth(session: SessionDep, settings: Annotated[Settings, Depends(get_settings)]) -> AuthService:
    return AuthService(AuthRepository(session), settings)


def _account_recovery(session: SessionDep) -> AccountRecoveryService:
    return AccountRecoveryService(
        AccountRecoveryRepository(session),
        password_hasher,
        transaction=session.begin,
    )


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


def _conversations(session: SessionDep) -> ConversationService:
    return build_conversation_service(session)


def _conversation_write(session: WriteSessionDep) -> ConversationService:
    return build_conversation_service(session)


def _commands(session: SessionDep) -> CommandService:
    return build_command_service(session)


def _runs(session: SessionDep) -> AgentRunService:
    return build_run_service(session)


def _run_lifecycle(session: SessionDep) -> RunExecutionCoordinator:
    return RunExecutionCoordinator(SqlAlchemyRunUnitOfWork(session))


def _scheduling(session: SessionDep) -> SchedulingService:
    return build_scheduling_service(session)


def _scheduling_write(session: WriteSessionDep) -> SchedulingService:
    return build_scheduling_service(session)


def _reminders(session: SessionDep) -> ReminderService:
    return build_reminder_service(session)


def _reminder_write(session: WriteSessionDep) -> ReminderService:
    return build_reminder_service(session)


def _voice(session: SessionDep) -> VoiceTranscriptionService:
    return VoiceTranscriptionService(VoiceTranscriptRepository(session))


def _database_ping(session: SessionDep) -> Callable[[], Awaitable[None]]:
    return partial(ping_database, session)


AuthServiceDep = Annotated[AuthService, Depends(_auth)]
AccountRecoveryDep = Annotated[AccountRecoveryService, Depends(_account_recovery)]
ConversationDep = Annotated[ConversationService, Depends(_conversations)]
ConversationWriteDep = Annotated[ConversationService, Depends(_conversation_write)]
CommandDep = Annotated[CommandService, Depends(_commands)]
RunDep = Annotated[AgentRunService, Depends(_runs)]
RunLifecycleDep = Annotated[RunExecutionCoordinator, Depends(_run_lifecycle)]
SchedulingDep = Annotated[SchedulingService, Depends(_scheduling)]
SchedulingWriteDep = Annotated[SchedulingService, Depends(_scheduling_write)]
ReminderDep = Annotated[ReminderService, Depends(_reminders)]
ReminderWriteDep = Annotated[ReminderService, Depends(_reminder_write)]
VoiceDep = Annotated[VoiceTranscriptionService, Depends(_voice)]
DatabasePingDep = Annotated[Callable[[], Awaitable[None]], Depends(_database_ping)]
