"""Persistence port for idempotent command claims."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from dayboard.domain.idempotency import IdempotencyClaim, IdempotencyRecord
from dayboard.domain.identity import UserContext


class IdempotencyStore(Protocol):
    async def get(
        self,
        context: UserContext,
        *,
        key: str,
    ) -> IdempotencyRecord | None: ...

    async def claim(
        self,
        context: UserContext,
        *,
        key: str,
        request_hash: str,
        run_id: UUID,
    ) -> IdempotencyClaim: ...
