"""Wire Dayboard conversation, command submission and Run services."""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.command_submission_service import CommandSubmissionService
from dayboard.app.conversation_service import ConversationService
from dayboard.app.idempotency_service import IdempotencyService
from dayboard.app.run_execution_coordinator import RunExecutionCoordinator
from dayboard.app.run_service import AgentRunService
from dayboard.app.run_unit_of_work import PlatformUnitOfWork, PlatformUnitOfWorkFactory

from dayboard.db.conversation_repositories import (
    ConversationStateRepository,
    ConversationThreadRepository,
)
from dayboard.db.platform_uow import SqlAlchemyPlatformUnitOfWork
from dayboard.db.run_repositories import AgentRunEventRepository
from dayboard.db.session import SessionLocal


SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass(frozen=True, slots=True)
class PlatformServiceScope:
    unit_of_work: SqlAlchemyPlatformUnitOfWork
    conversations: ConversationService
    runs: AgentRunService
    submissions: CommandSubmissionService
    idempotency: IdempotencyService
    execution: RunExecutionCoordinator


def build_platform_unit_of_work(session: AsyncSession) -> SqlAlchemyPlatformUnitOfWork:
    return SqlAlchemyPlatformUnitOfWork(session)


def build_platform_unit_of_work_factory(
    session_factory: SessionFactory = SessionLocal,
) -> PlatformUnitOfWorkFactory:
    @asynccontextmanager
    async def create_unit_of_work() -> AsyncIterator[PlatformUnitOfWork]:
        async with session_factory() as session:
            yield build_platform_unit_of_work(session)

    return create_unit_of_work


def build_platform_services(session: AsyncSession) -> PlatformServiceScope:
    unit_of_work = build_platform_unit_of_work(session)
    return PlatformServiceScope(
        unit_of_work=unit_of_work,
        conversations=ConversationService(
            threads=unit_of_work.threads,
            events=unit_of_work.events,
            states=unit_of_work.states,
        ),
        runs=AgentRunService(unit_of_work),
        submissions=CommandSubmissionService(unit_of_work),
        idempotency=IdempotencyService(unit_of_work),
        execution=RunExecutionCoordinator(unit_of_work),
    )


def build_conversation_service(session: AsyncSession) -> ConversationService:
    return ConversationService(
        threads=ConversationThreadRepository(session),
        events=AgentRunEventRepository(session),
        states=ConversationStateRepository(session),
    )


def build_run_service(session: AsyncSession) -> AgentRunService:
    return AgentRunService(build_platform_unit_of_work(session))


def build_idempotency_service(session: AsyncSession) -> IdempotencyService:
    return IdempotencyService(build_platform_unit_of_work(session))
