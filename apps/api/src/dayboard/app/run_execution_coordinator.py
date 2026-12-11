"""Transactional Run lifecycle coordination around an injected execution driver."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

import structlog

from dayboard.app.conversation_presentations import (
    build_dayboard_presentation,
    dayboard_presentation_parts,
)
from dayboard.app.conversation_service import ConversationService
from dayboard.app.run_service import AgentRunService
from dayboard.domain.errors import RunNotFoundError
from dayboard.domain.events import build_interaction_state_event_extension
from dayboard.domain.execution import (
    RunExecutionFailure,
    RunExecutionOutcome,
    RunExecutionOutcomeKind,
)
from dayboard.domain.identity import UserContext
from dayboard.domain.runs import AgentRun, AgentRunStatus
from dayboard.app.execution_ports import RunExecutionDriver
from dayboard.app.run_unit_of_work import RunUnitOfWork


TERMINAL_RUN_STATUSES = frozenset(
    {
        AgentRunStatus.completed,
        AgentRunStatus.failed,
        AgentRunStatus.cancelled,
        AgentRunStatus.needs_clarification,
    }
)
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

    async def get_active_thread_run(self, context: UserContext, thread_id: UUID) -> AgentRun | None:
        await self.conversations.require_thread(context, thread_id)
        return await self.runs.get_active_thread_run(context, thread_id)

    async def read_stream_snapshot(
        self,
        context: UserContext,
        run_id: UUID,
    ) -> tuple[AgentRun | None, list[dict]]:
        try:
            run = await self.runs.get_run(context, run_id)
            if run is None or run.status not in TERMINAL_RUN_STATUSES:
                return run, []
            assistant = await self.conversations.get_assistant_message_for_run(context, run_id)
            return run, dayboard_presentation_parts(assistant.presentation if assistant else None)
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

    async def execute(
        self,
        context: UserContext,
        run_id: UUID,
        driver: RunExecutionDriver,
    ) -> None:
        try:
            run = await self.runs.get_run(context, run_id)
            if run is None:
                raise LookupError(f"Run {run_id} not found")
            if run.status in TERMINAL_RUN_STATUSES:
                await self.unit_of_work.rollback()
                return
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
                await self.unit_of_work.rollback()
                raise asyncio.CancelledError()

            if outcome.kind == RunExecutionOutcomeKind.needs_interaction:
                assert outcome.interaction is not None
                assert outcome.interaction_expires_at is not None
                if outcome.interaction.source_run_id != run.id:
                    raise ValueError("Interaction source_run_id must match the completing Run")
                state = await self.conversations.set_interaction(
                    context,
                    thread_id=run.thread_id,
                    interaction=outcome.interaction,
                    expires_at=outcome.interaction_expires_at,
                )
                transitioned = await self.runs.mark_needs_clarification(
                    context,
                    run,
                    question=outcome.result_message,
                    extension=build_interaction_state_event_extension(state.version),
                )
            else:
                transitioned = await self.runs.mark_completed(
                    context,
                    run,
                    result_message=outcome.result_message,
                )
                await self.conversations.clear_interaction(context, run.thread_id)

            if not transitioned:
                await self.unit_of_work.rollback()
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
