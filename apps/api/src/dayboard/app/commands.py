from __future__ import annotations

from collections.abc import Awaitable, Callable
from uuid import UUID

import structlog

from dayboard.app.command_submission_service import CommandSubmissionService
from dayboard.app.run_execution_coordinator import RunExecutionCoordinator
from dayboard.domain.commands import CommandSubmission
from dayboard.domain.execution import RunExecutionFailure
from dayboard.domain.identity import UserContext
from dayboard.app.clarifications import ClarificationService
from dayboard.app.command_schemas import CommandRequest


logger = structlog.get_logger(__name__)


class CommandQueueUnavailableError(RuntimeError):
    def __init__(self, run_id: UUID) -> None:
        super().__init__("Command queue unavailable")
        self.run_id = run_id


class CommandService:
    """Persist commands and dispatch newly created Runs when a queue is supplied."""

    def __init__(
        self,
        submissions: CommandSubmissionService,
        clarifications: ClarificationService,
        execution: RunExecutionCoordinator,
        failure_projector: Callable[[Exception], RunExecutionFailure],
    ) -> None:
        self.submissions = submissions
        self.clarifications = clarifications
        self.execution = execution
        self.failure_projector = failure_projector

    async def create_command_run(
        self,
        context: UserContext,
        request: CommandRequest,
        idempotency_key: str | None = None,
    ) -> UUID:
        result = await self.create_or_get_command_run(
            context,
            request,
            idempotency_key=idempotency_key,
        )
        return result.run_id

    async def create_or_get_command_run(
        self,
        context: UserContext,
        request: CommandRequest,
        *,
        idempotency_key: str | None = None,
        thread_id: UUID | None = None,
        conversation_message: str | None = None,
        enqueue: Callable[[UUID], Awaitable[None]] | None = None,
    ) -> CommandSubmission:
        creation = await self.submissions.submit(
            context,
            input_message=request.message,
            thread_id=thread_id,
            thread_title=request.message[:80],
            conversation_message=conversation_message,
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
        if enqueue is not None and creation.created:
            await self._enqueue(context, creation.run_id, enqueue)
        return creation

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
            existing = await self.submissions.find_existing(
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
        creation = await self.submissions.submit(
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
        if enqueue is not None and creation.created:
            await self._enqueue(context, creation.run_id, enqueue)
        return creation

    async def _enqueue(
        self, context: UserContext, run_id: UUID, enqueue: Callable[[UUID], Awaitable[None]],
    ) -> None:
        try:
            await enqueue(run_id)
        except Exception as exc:
            await self.execution.fail(context, run_id, self.failure_projector(exc))
            raise CommandQueueUnavailableError(run_id) from exc
