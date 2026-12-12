"""Build conversation and Run services from a database session."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.contracts.run_unit_of_work import RunUnitOfWork
from app.db.session import SessionLocal
from app.dependencies.session import SessionDep
from app.repositories.conversation_repositories import (
    ConversationStateRepository,
    ConversationThreadRepository,
)
from app.repositories.run_repositories import AgentRunEventRepository, AgentRunRepository
from app.services.conversation_service import ConversationService
from app.services.run_execution_coordinator import RunExecutionCoordinator
from app.services.run_service import AgentRunService


def build_conversation_service(session: SessionDep) -> ConversationService:
    return ConversationService(
        threads=ConversationThreadRepository(session),
        events=AgentRunEventRepository(session),
        states=ConversationStateRepository(session),
    )


def build_run_service(session: SessionDep) -> AgentRunService:
    return AgentRunService(AgentRunRepository(session), AgentRunEventRepository(session))


def build_run_coordinator(unit_of_work: RunUnitOfWork) -> RunExecutionCoordinator:
    return RunExecutionCoordinator(
        unit_of_work=unit_of_work,
        runs=AgentRunService(unit_of_work.runs, unit_of_work.events),
        conversations=ConversationService(
            threads=unit_of_work.threads,
            events=unit_of_work.events,
            states=unit_of_work.states,
        ),
    )


@asynccontextmanager
async def open_runtime_event_service() -> AsyncIterator[AgentRunService]:
    async with SessionLocal.begin() as session:
        yield build_run_service(session)
