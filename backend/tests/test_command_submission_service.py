from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.services.run_execution_coordinator import RunExecutionCoordinator
from app.services.clarification_service import ClarificationService
from app.services.command_service import CommandService
from app.domain.conversations import (
    ConversationRole,
    ConversationThread,
    ConversationThreadStatus,
)
from app.domain.errors import (
    ConversationArchivedError,
    IdempotencyConflictError,
    InteractionConflictError,
)
from app.domain.idempotency import IdempotencyClaim, IdempotencyRecord
from app.domain.identity import UserContext
from app.domain.runs import AgentRun, AgentRunEvent, AgentRunEventCategory, AgentRunStatus


def _context() -> UserContext:
    return UserContext(
        user_id=uuid4(),
        timezone="Asia/Shanghai",
        locale="zh-CN",
    )


def _thread(context: UserContext) -> ConversationThread:
    now = datetime.now(UTC)
    return ConversationThread(
        id=uuid4(),
        user_id=context.user_id,
        is_primary=False,
        title="记录",
        status=ConversationThreadStatus.active,
        summary=None,
        created_at=now,
        updated_at=now,
    )


def _run(context: UserContext, thread_id, run_id=None) -> AgentRun:
    now = datetime.now(UTC)
    return AgentRun(
        id=run_id or uuid4(),
        user_id=context.user_id,
        thread_id=thread_id,
        status=AgentRunStatus.queued,
        message_count=1,
        first_human_message="记录今天的数据",
        created_at=now,
        updated_at=now,
    )


def _claim(context: UserContext, *, request_hash: str, created: bool) -> IdempotencyClaim:
    return IdempotencyClaim(
        record=IdempotencyRecord(
            id=uuid4(),
            user_id=context.user_id,
            key="request-1",
            request_hash=request_hash,
            run_id=uuid4(),
            created_at=datetime.now(UTC),
        ),
        created=created,
    )


def _commands(unit_of_work) -> CommandService:
    execution = RunExecutionCoordinator(unit_of_work)
    return CommandService(
        unit_of_work=unit_of_work,
        conversations=execution.conversations,
        runs=execution.runs,
        clarifications=ClarificationService(execution.conversations),
        on_enqueue_failure=AsyncMock(),
    )


def _unit_of_work():
    async def append_message_once(*args, **kwargs):
        del args
        role = kwargs["role"]
        return AgentRunEvent(
            id=uuid4(),
            thread_id=kwargs["thread_id"],
            run_id=kwargs["run_id"],
            seq=1,
            event_type={
                ConversationRole.user: "message.human",
                ConversationRole.assistant: "message.ai",
            }[role],
            category=AgentRunEventCategory.message,
            content=kwargs["content"],
            extension=kwargs.get("extension"),
            created_at=datetime.now(UTC),
        )

    return SimpleNamespace(
        threads=SimpleNamespace(
            create=AsyncMock(),
            get=AsyncMock(),
            get_or_create_primary=AsyncMock(),
            update_summary=AsyncMock(),
        ),
        states=SimpleNamespace(
            get=AsyncMock(),
            set_interaction=AsyncMock(),
            consume_interaction=AsyncMock(),
            clear_interaction=AsyncMock(),
        ),
        runs=SimpleNamespace(
            create=AsyncMock(),
            transition_status=AsyncMock(),
            get=AsyncMock(),
            get_for_update=AsyncMock(),
            get_for_worker=AsyncMock(),
            get_active_for_thread=AsyncMock(),
        ),
        events=SimpleNamespace(
            append=AsyncMock(),
            append_message_once=AsyncMock(side_effect=append_message_once),
            append_execution_input_once=AsyncMock(),
            get_execution_input_for_run=AsyncMock(return_value=None),
            get_message_for_run=AsyncMock(),
            list_for_run=AsyncMock(),
            list_messages_for_thread=AsyncMock(),
            list_message_page_for_thread=AsyncMock(),
        ),
        idempotency=SimpleNamespace(
            get=AsyncMock(),
            claim=AsyncMock(),
        ),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )


def test_command_submission_commits_all_records_once() -> None:
    async def scenario() -> None:
        context = _context()
        unit_of_work = _unit_of_work()
        thread = _thread(context)
        claim = _claim(context, request_hash="unused-for-new-claim", created=True)
        run = _run(context, thread.id, claim.record.run_id)
        unit_of_work.idempotency.claim.return_value = claim
        unit_of_work.threads.create.return_value = thread
        unit_of_work.runs.create.return_value = run

        result = await _commands(unit_of_work).submit(
            context,
            input_message=run.first_human_message,
            thread_title=thread.title,
            idempotency_key=claim.record.key,
            request_identity="new:request",
        )

        assert result.created
        assert result.run_id == run.id
        unit_of_work.events.append.assert_awaited_once()
        unit_of_work.events.append_message_once.assert_awaited_once()
        unit_of_work.commit.assert_awaited_once()
        unit_of_work.rollback.assert_not_awaited()

    asyncio.run(scenario())


def test_command_submission_reuses_matching_claim_without_new_records() -> None:
    async def scenario() -> None:
        context = _context()
        unit_of_work = _unit_of_work()
        request_identity = "thread:request"
        claim = _claim(
            context,
            request_hash=sha256(request_identity.encode("utf-8")).hexdigest(),
            created=False,
        )
        existing = _run(context, uuid4(), claim.record.run_id)
        unit_of_work.idempotency.claim.return_value = claim
        unit_of_work.runs.get.return_value = existing

        result = await _commands(unit_of_work).submit(
            context,
            input_message=existing.first_human_message,
            idempotency_key=claim.record.key,
            request_identity=request_identity,
        )

        assert not result.created
        assert result.run_id == existing.id
        unit_of_work.threads.create.assert_not_awaited()
        unit_of_work.runs.create.assert_not_awaited()
        unit_of_work.events.append_message_once.assert_not_awaited()
        unit_of_work.commit.assert_awaited_once()
        unit_of_work.rollback.assert_not_awaited()

    asyncio.run(scenario())


def test_command_submission_rolls_back_conflicts_and_partial_writes() -> None:
    async def scenario() -> None:
        context = _context()
        conflict_uow = _unit_of_work()
        conflict_uow.idempotency.claim.return_value = _claim(
            context,
            request_hash="different-request",
            created=False,
        )
        with pytest.raises(IdempotencyConflictError):
            await _commands(conflict_uow).submit(
                context,
                input_message="记录今天的数据",
                idempotency_key="request-1",
                request_identity="current-request",
            )
        conflict_uow.commit.assert_not_awaited()
        conflict_uow.rollback.assert_awaited_once()

        failed_uow = _unit_of_work()
        thread = _thread(context)
        failed_uow.threads.create.return_value = thread
        failed_uow.runs.create.return_value = _run(context, thread.id)
        failed_uow.events.append.side_effect = RuntimeError("event append failed")
        with pytest.raises(RuntimeError, match="event append failed"):
            await _commands(failed_uow).submit(
                context,
                input_message="记录今天的数据",
            )
        failed_uow.commit.assert_not_awaited()
        failed_uow.rollback.assert_awaited_once()

    asyncio.run(scenario())


def test_command_submission_consumes_interaction_in_the_creation_transaction() -> None:
    async def scenario() -> None:
        context = _context()
        unit_of_work = _unit_of_work()
        thread = _thread(context)
        run = _run(context, thread.id)
        unit_of_work.threads.get.return_value = thread
        unit_of_work.states.consume_interaction.return_value = SimpleNamespace(version=2)
        unit_of_work.runs.create.return_value = run

        result = await _commands(unit_of_work).submit(
            context,
            input_message="continue",
            thread_id=thread.id,
            consume_interaction_version=1,
        )

        assert result.created
        unit_of_work.states.consume_interaction.assert_awaited_once()
        unit_of_work.runs.create.assert_awaited_once()
        unit_of_work.events.append_message_once.assert_awaited_once()
        unit_of_work.events.append_execution_input_once.assert_not_awaited()
        unit_of_work.commit.assert_awaited_once()
        unit_of_work.rollback.assert_not_awaited()

    asyncio.run(scenario())


def test_command_submission_persists_distinct_trusted_execution_input() -> None:
    async def scenario() -> None:
        context = _context()
        unit_of_work = _unit_of_work()
        thread = _thread(context)
        run = _run(context, thread.id)
        unit_of_work.threads.get.return_value = thread
        unit_of_work.runs.create.return_value = run

        await _commands(unit_of_work).submit(
            context,
            input_message='{"candidate_id":"trusted-id"}',
            conversation_message="选择候选案例",
            thread_id=thread.id,
        )

        unit_of_work.events.append_execution_input_once.assert_awaited_once_with(
            context,
            thread_id=thread.id,
            run_id=run.id,
            content='{"candidate_id":"trusted-id"}',
        )

    asyncio.run(scenario())


def test_command_submission_rejects_an_archived_thread_before_writing() -> None:
    async def scenario() -> None:
        context = _context()
        unit_of_work = _unit_of_work()
        thread = _thread(context).model_copy(
            update={"status": ConversationThreadStatus.archived}
        )
        unit_of_work.threads.get.return_value = thread

        with pytest.raises(ConversationArchivedError):
            await _commands(unit_of_work).submit(
                context,
                input_message="记录今天的数据",
                thread_id=thread.id,
            )

        unit_of_work.runs.create.assert_not_awaited()
        unit_of_work.events.append.assert_not_awaited()
        unit_of_work.events.append_message_once.assert_not_awaited()
        unit_of_work.commit.assert_not_awaited()
        unit_of_work.rollback.assert_awaited_once()

    asyncio.run(scenario())


def test_command_submission_rolls_back_when_interaction_compare_and_swap_fails() -> None:
    async def scenario() -> None:
        context = _context()
        unit_of_work = _unit_of_work()
        thread = _thread(context)
        unit_of_work.threads.get.return_value = thread
        unit_of_work.states.consume_interaction.return_value = None

        with pytest.raises(InteractionConflictError):
            await _commands(unit_of_work).submit(
                context,
                input_message="continue",
                thread_id=thread.id,
                consume_interaction_version=1,
            )

        unit_of_work.runs.create.assert_not_awaited()
        unit_of_work.events.append.assert_not_awaited()
        unit_of_work.events.append_message_once.assert_not_awaited()
        unit_of_work.commit.assert_not_awaited()
        unit_of_work.rollback.assert_awaited_once()

    asyncio.run(scenario())


def test_command_submission_finds_an_idempotent_retry_before_reading_interaction() -> None:
    async def scenario() -> None:
        context = _context()
        unit_of_work = _unit_of_work()
        request_identity = "thread:clarification:1:candidate_1"
        record = _claim(
            context,
            request_hash=sha256(request_identity.encode("utf-8")).hexdigest(),
            created=False,
        ).record
        existing = _run(context, uuid4(), record.run_id)
        unit_of_work.idempotency.get.return_value = record
        unit_of_work.runs.get.return_value = existing

        result = await _commands(unit_of_work).find_existing(
            context,
            idempotency_key=record.key,
            request_identity=request_identity,
        )

        assert result is not None
        assert not result.created
        assert result.run_id == existing.id
        unit_of_work.states.get.assert_not_awaited()
        unit_of_work.idempotency.claim.assert_not_awaited()
        unit_of_work.commit.assert_awaited_once()

    asyncio.run(scenario())
