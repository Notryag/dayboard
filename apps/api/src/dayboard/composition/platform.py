"""Wire Dayboard conversation, command submission and Run services."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.command_submission_service import CommandSubmissionService
from dayboard.app.conversation_service import ConversationService
from dayboard.app.run_execution_coordinator import RunExecutionCoordinator
from dayboard.app.run_service import AgentRunService

from dayboard.db.conversation_repositories import (
    ConversationStateRepository,
    ConversationThreadRepository,
)
from dayboard.db.platform_uow import SqlAlchemyRunUnitOfWork
from dayboard.db.run_repositories import AgentRunEventRepository, AgentRunRepository
from dayboard.db.session import SessionLocal


@dataclass(frozen=True, slots=True)
class PlatformServiceScope:
    unit_of_work: SqlAlchemyRunUnitOfWork
    conversations: ConversationService
    runs: AgentRunService
    submissions: CommandSubmissionService
    execution: RunExecutionCoordinator


def build_platform_services(session: AsyncSession) -> PlatformServiceScope:
    unit_of_work = SqlAlchemyRunUnitOfWork(session)
    return PlatformServiceScope(
        unit_of_work=unit_of_work,
        conversations=ConversationService(
            threads=unit_of_work.threads,
            events=unit_of_work.events,
            states=unit_of_work.states,
        ),
        runs=AgentRunService(unit_of_work.runs, unit_of_work.events),
        submissions=CommandSubmissionService(unit_of_work),
        execution=RunExecutionCoordinator(unit_of_work),
    )


def build_conversation_service(session: AsyncSession) -> ConversationService:
    return ConversationService(
        threads=ConversationThreadRepository(session),
        events=AgentRunEventRepository(session),
        states=ConversationStateRepository(session),
    )


def build_run_service(session: AsyncSession) -> AgentRunService:
    return AgentRunService(AgentRunRepository(session), AgentRunEventRepository(session))


@asynccontextmanager
async def open_runtime_event_service() -> AsyncIterator[AgentRunService]:
    async with SessionLocal.begin() as session:
        yield build_run_service(session)
