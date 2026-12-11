"""SQLAlchemy stores sharing a transaction for conversation and Run writes."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.conversation_repositories import (
    ConversationStateRepository,
    ConversationThreadRepository,
)
from app.repositories.run_repositories import (
    AgentRunEventRepository,
    AgentRunRepository,
    PostgresIdempotencyStore,
)


class SqlAlchemyRunUnitOfWork:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.threads = ConversationThreadRepository(session)
        self.states = ConversationStateRepository(session)
        self.runs = AgentRunRepository(session)
        self.events = AgentRunEventRepository(session)
        self.idempotency = PostgresIdempotencyStore(session)

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()
