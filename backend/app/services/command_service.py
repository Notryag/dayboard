from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from hashlib import sha256
from uuid import UUID, uuid4

import structlog

from app.contracts.run_unit_of_work import RunUnitOfWork
from app.domain.commands import CommandSubmission
from app.domain.conversations import ConversationRole
from app.domain.errors import IdempotencyConflictError, IdempotencyTargetNotFoundError
from app.domain.idempotency import IdempotencyRecord
from app.domain.identity import UserContext
from app.schemas.commands import CommandRequest
from app.services.clarification_service import ClarificationService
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
    clarifications: ClarificationService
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

    async def create_or_get_clarification_run(
        self,
        context: UserContext,
        *,
        thread_id: UUID,
        state_version: int,
        option_key: str,
        idempotency_key: str | None = None,
        enqueue: Callable[[UUID], Awaitable[None]] | None = None,
    ) -> CommandSubmission:
        request_identity = f"{thread_id}:clarification:{state_version}:{option_key}"
        if idempotency_key is not None:
            existing = await self.find_existing(
                context,
                idempotency_key=idempotency_key,
                request_identity=request_identity,
            )
            if existing is not None:
                return existing

        choice = await self.clarifications.resolve_choice(
            context,
            thread_id=thread_id,
            state_version=state_version,
            option_key=option_key,
        )
        creation = await self.submit(
            context,
            input_message=choice.agent_message,
            thread_id=thread_id,
            conversation_message=choice.display_message,
            idempotency_key=idempotency_key,
            request_identity=request_identity if idempotency_key is not None else None,
            consume_interaction_version=state_version,
        )
        logger.info(
            "dayboard.clarification.run_queued",
            run_id=str(creation.run_id),
            thread_id=str(creation.thread_id),
            source_state_version=state_version,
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
        conversation_message: str | None = None,
        idempotency_key: str | None = None,
        request_identity: str | None = None,
        consume_interaction_version: int | None = None,
    ) -> CommandSubmission:
        try:
            run_id: UUID | None = None
            if idempotency_key is not None:
                if request_identity is None:
                    raise ValueError("request_identity is required with an idempotency key")
                request_hash = _request_hash(request_identity)
                claim = await self.unit_of_work.idempotency.claim(
                    context,
                    key=idempotency_key,
                    request_hash=request_hash,
                    run_id=uuid4(),
                )
                if not claim.created:
                    existing = await self._existing_submission(context, claim.record, request_hash)
                    await self.unit_of_work.commit()
                    return existing
                run_id = claim.record.run_id

            if thread_id is None:
                thread = await self.conversations.create_thread(
                    context,
                    title=thread_title,
                )
                thread_id = thread.id
            else:
                await self.conversations.require_active_thread(context, thread_id)

            if consume_interaction_version is not None:
                await self.conversations.consume_interaction(
                    context,
                    thread_id=thread_id,
                    expected_version=consume_interaction_version,
                )

            display_message = input_message if conversation_message is None else conversation_message
            run = await self.runs.create_run(
                context,
                first_human_message=display_message,
                thread_id=thread_id,
                run_id=run_id,
            )
            await self.conversations.append_message(
                context,
                thread_id=thread_id,
                run_id=run.id,
                role=ConversationRole.user,
                content=display_message,
            )
            if display_message != input_message:
                await self.unit_of_work.events.append_execution_input_once(
                    context,
                    thread_id=thread_id,
                    run_id=run.id,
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

    async def find_existing(
        self,
        context: UserContext,
        *,
        idempotency_key: str,
        request_identity: str,
    ) -> CommandSubmission | None:
        # Resolve retries before reading a choice that may already be consumed.
        try:
            record = await self.unit_of_work.idempotency.get(context, key=idempotency_key)
            existing = None
            if record is not None:
                existing = await self._existing_submission(
                    context, record, _request_hash(request_identity)
                )
            await self.unit_of_work.commit()
            return existing
        except BaseException:
            await self.unit_of_work.rollback()
            raise

    async def _existing_submission(
        self, context: UserContext, record: IdempotencyRecord, request_hash: str
    ) -> CommandSubmission:
        if record.request_hash != request_hash:
            raise IdempotencyConflictError(
                "Idempotency-Key was already used for a different request"
            )
        run = await self.runs.get_run(context, record.run_id)
        if run is None:
            raise IdempotencyTargetNotFoundError("Idempotency key references a missing run")
        return CommandSubmission(
            run_id=run.id, status=run.status, created=False, thread_id=run.thread_id
        )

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
