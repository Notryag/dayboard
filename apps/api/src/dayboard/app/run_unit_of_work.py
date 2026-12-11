"""Transaction boundaries for conversation, Run and idempotency writes."""

from __future__ import annotations

from typing import Protocol

from dayboard.db.conversation_repositories import (
    ConversationStateRepository,
    ConversationThreadRepository,
)
from dayboard.db.run_repositories import (
    AgentRunEventRepository,
    AgentRunRepository,
    PostgresIdempotencyStore,
)


class RunUnitOfWork(Protocol):
    """Stores participating in the same Run lifecycle transaction."""

    threads: ConversationThreadRepository
    states: ConversationStateRepository
    runs: AgentRunRepository
    events: AgentRunEventRepository
    idempotency: PostgresIdempotencyStore

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...
