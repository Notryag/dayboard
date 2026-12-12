"""Transactional Run lifecycle coordination around an injected execution driver."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

import structlog

from app.contracts.conversation_presentations import (
    build_dayboard_presentation,
    dayboard_presentation_parts,
    project_dayboard_presentation,
)
from app.contracts.execution_ports import RunExecutionDriver
from app.contracts.run_unit_of_work import RunUnitOfWork
from app.domain.errors import RunNotFoundError
from app.domain.events import build_interaction_state_event_extension
from app.domain.execution import (
    RunExecutionFailure,
    RunExecutionOutcome,
    RunExecutionOutcomeKind,
)
from app.domain.identity import UserContext
from app.domain.runs import TERMINAL_RUN_STATUSES, AgentRun, AgentRunStatus
from app.services.conversation_service import ConversationService
from app.services.run_receipts import load_run_receipts, merge_receipt_parts
from app.services.run_service import AgentRunService

logger = structlog.get_logger(__name__)


class RunExecutionCoordinator:
    def __init__(self, unit_of_work: RunUnitOfWork) -> None:
        self.unit_of_work = unit_of_work
        self.runs = AgentRunService(unit_of_work.runs, unit_of_work.events)
        self.conversations = ConversationService(
            threads=unit_of_work.threads,
            events=unit_of_work.events,
            states=unit_of_work.states,
        )

    async def save_stream_results(
        self, context: UserContext, run: AgentRun, parts: list[dict]
    ) -> None:
        try:
            latest = await self.runs.get_run_for_update(context, run.id)
            if latest is None or latest.status != AgentRunStatus.running:
                raise asyncio.CancelledError()
            await self.conversations.upsert_assistant_message(
                context,
                thread_id=run.thread_id,
                run_id=run.id,
                content="",
                presentation=build_dayboard_presentation(parts),
            )
            await self.unit_of_work.commit()
        except BaseException:
            await self.unit_of_work.rollback()
            raise

    async def save_summary(self, context: UserContext, thread_id: UUID, summary: str) -> None:
        try:
            await self.conversations.update_summary(context, thread_id, summary)
            await self.unit_of_work.commit()
        except BaseException:
            await self.unit_of_work.rollback()
            raise

    async def restore_receipt_parts(
        self, context: UserContext, run_id: UUID, parts: list[dict]
    ) -> list[dict]:
        receipts = await load_run_receipts(self.unit_of_work.events, context, run_id)
        return merge_receipt_parts(parts, receipts)

    async def read_stream_snapshot(
        self,
        context: UserContext,
        run_id: UUID,
    ) -> tuple[AgentRun | None, dict]:
        try:
            run = await self.runs.get_run(context, run_id)
            if run is None or run.status not in TERMINAL_RUN_STATUSES:
                return run, {}
            assistant = await self.conversations.get_assistant_message_for_run(context, run_id)
            presentation = project_dayboard_presentation(
                assistant.presentation if assistant else None
            )
            if presentation is None:
                return run, {"parts": []}
            return run, presentation.payload.model_dump(mode="json")
        finally:
            # Release the read transaction before the caller waits on the stream.
            await self.unit_of_work.rollback()

    async def cancel(
        self,
        context: UserContext,
        run_id: UUID,
        *,
        publish: Callable[[str, str, dict], Awaitable[None]],
        abort_queued_job: Callable[[UUID], Awaitable[bool]],
    ) -> AgentRun:
        content = "请求已取消"
        parts: list[dict] = []
        try:
            run = await self.runs.get_run_for_update(context, run_id)
            if run is None:
                raise RunNotFoundError("Run not found")
            transitioned = await self.runs.mark_cancelled(context, run, event_content=content)
            if transitioned:
                assistant = await self.conversations.get_assistant_message_for_run(context, run.id)
                parts = dayboard_presentation_parts(assistant.presentation if assistant else None)
                await self.conversations.upsert_assistant_message(
                    context,
                    thread_id=run.thread_id,
                    run_id=run.id,
                    content=content,
                    presentation=build_dayboard_presentation(parts),
                )
            await self.unit_of_work.commit()
        except BaseException:
            await self.unit_of_work.rollback()
            raise
        if transitioned:
            try:
                await publish(str(run.id), "run_cancelled", {"content": content, "parts": parts})
            except Exception:
                logger.warning(
                    "dayboard.run_stream.cancel_publish_failed",
                    run_id=str(run.id),
                    exc_info=True,
                )
        try:
            await abort_queued_job(run_id)
        except Exception:
            pass
        return await self.runs.require_run(context, run_id)

    async def execute_for_worker(
        self,
        run_id: UUID,
        driver: RunExecutionDriver,
        *,
        timezone: str,
        locale: str,
    ) -> None:
        """Restore the owner from the persisted Run before any user-scoped work."""
        try:
            run = await self.unit_of_work.runs.get_for_worker(run_id)
            if run is None:
                raise LookupError(f"Run {run_id} not found")
            if run.status in TERMINAL_RUN_STATUSES:
                await self.unit_of_work.rollback()
                return
            context = UserContext(user_id=run.user_id, timezone=timezone, locale=locale)
            if run.status == AgentRunStatus.queued:
                if not await self.runs.mark_running(context, run):
                    await self.unit_of_work.rollback()
                    return
                await self.unit_of_work.commit()
                run = run.model_copy(update={"status": AgentRunStatus.running})
            else:
                await self.unit_of_work.rollback()
        except BaseException:
            await self.unit_of_work.rollback()
            raise

        settled = False

        async def complete(outcome: RunExecutionOutcome) -> None:
            nonlocal settled
            if settled:
                raise RuntimeError("Run execution was already settled")
            await self._complete(context, run_id, outcome)
            settled = True

        async def fail(failure: RunExecutionFailure) -> bool:
            nonlocal settled
            if settled:
                return False
            transitioned = await self.fail(context, run_id, failure)
            settled = True
            return transitioned

        try:
            execution_input = await self.conversations.get_execution_input_for_run(context, run.id)
            if execution_input is None:
                raise RuntimeError(f"Run {run.id} has no persisted human message")
            # Reading the input starts another transaction after the running transition.
            await self.unit_of_work.rollback()
            await driver.execute(
                context,
                run,
                execution_input,
                on_completed=complete,
                on_failed=fail,
            )
            if not settled:
                raise RuntimeError("Run execution driver returned without settling the Run")
        except asyncio.CancelledError:
            await self.unit_of_work.rollback()
            raise
        except Exception as exc:
            if not settled:
                await self.fail(context, run_id, driver.failure_from_exception(exc))
            raise

    async def fail(
        self,
        context: UserContext,
        run_id: UUID,
        failure: RunExecutionFailure,
    ) -> bool:
        try:
            await self.unit_of_work.rollback()
            run = await self.runs.get_run_for_update(context, run_id)
            if run is None:
                raise LookupError(f"Run {run_id} not found")
            if run.status in TERMINAL_RUN_STATUSES:
                await self.unit_of_work.rollback()
                return False
            transitioned = await self.runs.mark_failed(
                context,
                run,
                error_type=failure.error_type,
                error_message=failure.error_message,
            )
            if not transitioned:
                await self.unit_of_work.rollback()
                return False
            await self.conversations.upsert_assistant_message(
                context,
                thread_id=run.thread_id,
                run_id=run.id,
                content=failure.error_message,
                presentation=failure.presentation,
            )
            await self.unit_of_work.commit()
            return True
        except BaseException:
            await self.unit_of_work.rollback()
            raise

    async def _complete(
        self,
        context: UserContext,
        run_id: UUID,
        outcome: RunExecutionOutcome,
    ) -> None:
        try:
            run = await self.runs.get_run_for_update(context, run_id)
            if run is None or run.status != AgentRunStatus.running:
                raise asyncio.CancelledError()

            extension = None
            if outcome.interaction is not None:
                assert outcome.interaction_expires_at is not None
                if outcome.interaction.source_run_id != run.id:
                    raise ValueError("Interaction source_run_id must match the completing Run")
                state = await self.conversations.set_interaction(
                    context,
                    thread_id=run.thread_id,
                    interaction=outcome.interaction,
                    expires_at=outcome.interaction_expires_at,
                )
                extension = build_interaction_state_event_extension(state.version)
            else:
                await self.conversations.clear_interaction(context, run.thread_id)

            if outcome.kind == RunExecutionOutcomeKind.needs_interaction:
                transitioned = await self.runs.mark_needs_clarification(
                    context,
                    run,
                    question=outcome.result_message,
                    extension=extension,
                )
            else:
                transitioned = await self.runs.mark_completed(
                    context,
                    run,
                    result_message=outcome.result_message,
                )

            if not transitioned:
                raise asyncio.CancelledError()
            await self.conversations.upsert_assistant_message(
                context,
                thread_id=run.thread_id,
                run_id=run.id,
                content=outcome.result_message,
                presentation=outcome.presentation,
            )
            await self.unit_of_work.commit()
        except BaseException:
            await self.unit_of_work.rollback()
            raise
