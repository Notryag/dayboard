"""Idempotency validation independent of persistence implementation."""

from __future__ import annotations

from hashlib import sha256
from uuid import UUID

from dayboard.domain.errors import IdempotencyConflictError
from dayboard.domain.idempotency import IdempotencyClaim, IdempotencyRecord
from dayboard.domain.identity import UserContext
from dayboard.app.idempotency_ports import IdempotencyStore


class IdempotencyService:
    def __init__(self, store: IdempotencyStore) -> None:
        self.store = store

    @staticmethod
    def request_hash(request_identity: str) -> str:
        return sha256(request_identity.encode("utf-8")).hexdigest()

    async def find_matching(
        self,
        context: UserContext,
        *,
        key: str,
        request_identity: str,
    ) -> IdempotencyRecord | None:
        record = await self.store.get(context, key=key)
        if record is None:
            return None
        if record.request_hash != self.request_hash(request_identity):
            raise IdempotencyConflictError(
                "Idempotency-Key was already used for a different request"
            )
        return record

    async def claim(
        self,
        context: UserContext,
        *,
        key: str,
        request_identity: str,
        run_id: UUID,
    ) -> IdempotencyClaim:
        request_hash = self.request_hash(request_identity)
        claim = await self.store.claim(
            context,
            key=key,
            request_hash=request_hash,
            run_id=run_id,
        )
        if not claim.created and claim.record.request_hash != request_hash:
            raise IdempotencyConflictError(
                "Idempotency-Key was already used for a different request"
            )
        return claim
