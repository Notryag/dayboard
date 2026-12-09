"""Transaction boundaries for conversation, Run and idempotency writes."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Protocol

from dayboard.app.conversation_ports import (
    ConversationStateStore,
    ConversationThreadStore,
)
from dayboard.app.idempotency_ports import IdempotencyStore
from dayboard.app.run_ports import RunEventStore, RunStore


class TransactionBoundary(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class ConversationUnitOfWork(TransactionBoundary, Protocol):
    threads: ConversationThreadStore
    states: ConversationStateStore
    events: RunEventStore


class RunUnitOfWork(TransactionBoundary, Protocol):
    runs: RunStore
    events: RunEventStore


class IdempotencyUnitOfWork(TransactionBoundary, Protocol):
    idempotency: IdempotencyStore


class PlatformUnitOfWork(
    ConversationUnitOfWork,
    RunUnitOfWork,
    IdempotencyUnitOfWork,
    Protocol,
):
    """Stores sharing one atomic transaction boundary."""


class PlatformUnitOfWorkFactory(Protocol):
    def __call__(self) -> AbstractAsyncContextManager[PlatformUnitOfWork]: ...
