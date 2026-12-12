"""Build conversation and Run services from a database session."""

from typing import Annotated

from fastapi import Depends

from app.contracts.run_event_extensions import ProjectedRuntimeEvent
from app.db.run_unit_of_work import SqlAlchemyRunUnitOfWork
from app.db.session import SessionLocal
from app.dependencies.session import SessionDep
from app.domain.identity import UserContext
from app.domain.runs import AgentRun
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


async def persist_runtime_event(
    context: UserContext, run: AgentRun, event: ProjectedRuntimeEvent
) -> None:
    # Each progress event must commit before the driver publishes it.
    async with SessionLocal.begin() as session:
        await build_run_service(session).record_runtime_event(context, run, event)


def build_run_coordinator(session: SessionDep) -> RunExecutionCoordinator:
    return RunExecutionCoordinator(SqlAlchemyRunUnitOfWork(session))


ConversationDep = Annotated[ConversationService, Depends(build_conversation_service)]
RunDep = Annotated[AgentRunService, Depends(build_run_service)]
RunLifecycleDep = Annotated[RunExecutionCoordinator, Depends(build_run_coordinator)]
