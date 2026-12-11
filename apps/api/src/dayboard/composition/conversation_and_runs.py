"""Build conversation and Run services from a database session."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.conversation_service import ConversationService
from dayboard.app.run_service import AgentRunService
from dayboard.db.conversation_repositories import (
    ConversationStateRepository,
    ConversationThreadRepository,
)
from dayboard.db.run_repositories import AgentRunEventRepository, AgentRunRepository
from dayboard.db.session import SessionLocal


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
