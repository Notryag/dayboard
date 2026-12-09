"""SQLAlchemy stores sharing a transaction for conversation and Run writes."""

from sqlalchemy.ext.asyncio import AsyncSession
from dayboard.app.conversation_ports import ConversationStateStore, ConversationThreadStore
from dayboard.app.idempotency_ports import IdempotencyStore
from dayboard.app.run_ports import RunEventStore, RunStore

from dayboard.db.conversation_repositories import (
    ConversationStateRepository,
    ConversationThreadRepository,
)
from dayboard.db.run_repositories import (
    AgentRunEventRepository,
    AgentRunRepository,
    PostgresIdempotencyStore,
)


class SqlAlchemyPlatformUnitOfWork:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.threads: ConversationThreadStore = ConversationThreadRepository(session)
        self.states: ConversationStateStore = ConversationStateRepository(session)
        self.runs: RunStore = AgentRunRepository(session)
        self.events: RunEventStore = AgentRunEventRepository(session)
        self.idempotency: IdempotencyStore = PostgresIdempotencyStore(session)

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()
