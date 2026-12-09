"""Transaction boundaries for conversation, Run and idempotency writes."""

from __future__ import annotations

from typing import Protocol

from dayboard.app.conversation_ports import (
    ConversationStateStore,
    ConversationThreadStore,
)
from dayboard.app.idempotency_ports import IdempotencyStore
from dayboard.app.run_ports import RunEventStore, RunStore


class RunUnitOfWork(Protocol):
    """Stores participating in the same Run lifecycle transaction."""

    threads: ConversationThreadStore
    states: ConversationStateStore
    runs: RunStore
    events: RunEventStore
    idempotency: IdempotencyStore

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...
