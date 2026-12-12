"""Build conversation and Run services from a database session."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends

from app.db.run_unit_of_work import SqlAlchemyRunUnitOfWork
from app.db.session import SessionLocal
from app.dependencies.session import SessionDep
from app.repositories.conversation_repository import (
    ConversationStateRepository,
    ConversationThreadRepository,
)
from app.repositories.run_repository import AgentRunEventRepository, AgentRunRepository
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


@asynccontextmanager
async def open_runtime_event_service() -> AsyncIterator[AgentRunService]:
    async with SessionLocal.begin() as session:
        yield build_run_service(session)


def build_run_coordinator(session: SessionDep) -> RunExecutionCoordinator:
    return RunExecutionCoordinator(SqlAlchemyRunUnitOfWork(session))


ConversationDep = Annotated[ConversationService, Depends(build_conversation_service)]
RunDep = Annotated[AgentRunService, Depends(build_run_service)]
RunLifecycleDep = Annotated[RunExecutionCoordinator, Depends(build_run_coordinator)]
