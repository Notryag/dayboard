"""Transaction boundaries for conversation and Run writes."""

from __future__ import annotations

from typing import Protocol

from app.repositories.conversation_repository import (
    ConversationThreadRepository,
)
from app.repositories.run_repository import (
    AgentRunEventRepository,
    AgentRunRepository,
)


class RunUnitOfWork(Protocol):
    """Stores participating in the same Run lifecycle transaction."""

    threads: ConversationThreadRepository
    runs: AgentRunRepository
    events: AgentRunEventRepository

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...
