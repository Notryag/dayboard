from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID

import structlog

from app.contracts.run_unit_of_work import RunUnitOfWork
from app.domain.commands import CommandSubmission
from app.domain.conversations import ConversationRole
from app.domain.identity import UserContext
from app.schemas.commands import CommandRequest
from app.services.conversation_service import ConversationService
from app.services.run_service import AgentRunService

logger = structlog.get_logger(__name__)


class CommandQueueUnavailableError(RuntimeError):
    def __init__(self, run_id: UUID) -> None:
        super().__init__("Command queue unavailable")
        self.run_id = run_id


@dataclass(kw_only=True)
class CommandService:
    """Commit commands atomically before dispatching newly created Runs."""

    unit_of_work: RunUnitOfWork
    conversations: ConversationService
    runs: AgentRunService
    on_enqueue_failure: Callable[[UserContext, UUID, Exception], Awaitable[None]]

    async def create_or_get_command_run(
        self,
        context: UserContext,
        request: CommandRequest,
        *,
        idempotency_key: str | None = None,
        thread_id: UUID | None = None,
        enqueue: Callable[[UUID], Awaitable[None]] | None = None,
    ) -> CommandSubmission:
        creation = await self.submit(
            context,
            input_message=request.message,
            thread_id=thread_id,
            thread_title=request.message[:80],
            idempotency_key=idempotency_key,
            request_identity=(
                f"{thread_id or 'new'}:{request.model_dump_json()}"
                if idempotency_key is not None
                else None
            ),
        )
        logger.info(
            "dayboard.command.run_queued",
            run_id=str(creation.run_id),
            thread_id=str(creation.thread_id),
            user_id=str(context.user_id),
            created=creation.created,
        )
        return await self._dispatch(context, creation, enqueue)

    async def submit(
        self,
        context: UserContext,
        *,
        input_message: str,
        thread_id: UUID | None = None,
        thread_title: str | None = None,
        idempotency_key: str | None = None,
        request_identity: str | None = None,
    ) -> CommandSubmission:
        try:
            request_hash = None
            if idempotency_key is not None:
                if request_identity is None:
                    raise ValueError("request_identity is required with an idempotency key")
                request_hash = _request_hash(request_identity)
                existing = await self.unit_of_work.runs.find_retry(
                    context, key=idempotency_key, request_hash=request_hash
                )
                if existing is not None:
                    await self.unit_of_work.commit()
                    return CommandSubmission(
                        run_id=existing.id,
                        status=existing.status,
                        created=False,
                        thread_id=existing.thread_id,
                    )

            if thread_id is None:
                thread = await self.conversations.create_thread(
                    context,
                    title=thread_title,
                )
                thread_id = thread.id
            else:
                await self.conversations.require_active_thread(context, thread_id)

            run = await self.runs.create_run(
                context,
                first_human_message=input_message,
                thread_id=thread_id,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
            )
            await self.conversations.append_message(
                context,
                thread_id=thread_id,
                run_id=run.id,
                role=ConversationRole.user,
                content=input_message,
            )
            await self.unit_of_work.commit()
            return CommandSubmission(
                run_id=run.id,
                status=run.status,
                created=True,
                thread_id=run.thread_id,
            )
        except BaseException:
            await self.unit_of_work.rollback()
            raise

    async def _dispatch(
        self,
        context: UserContext,
        creation: CommandSubmission,
        enqueue: Callable[[UUID], Awaitable[None]] | None,
    ) -> CommandSubmission:
        if creation.created and enqueue is not None:
            try:
                await enqueue(creation.run_id)
            except Exception as exc:
                await self.on_enqueue_failure(context, creation.run_id, exc)
                raise CommandQueueUnavailableError(creation.run_id) from exc
        return creation


def _request_hash(identity: str) -> str:
    return sha256(identity.encode("utf-8")).hexdigest()
