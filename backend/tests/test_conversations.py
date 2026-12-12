from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fake_runtime import fake_executor_factory
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from north import RuntimeStreamEvent
from north.runtime import MemoryStreamBridge
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.conversation_presentations import (
    build_dayboard_presentation,
    dayboard_presentation_parts,
)
from app.core.config import Settings
from app.db.provider_usage_settlement import SqlAlchemyProviderUsageSettlement
from app.db.session import SessionLocal
from app.dependencies.commands import build_command_service
from app.dependencies.conversation_and_runs import build_conversation_service, build_run_service
from app.dependencies.runs import build_run_execution_scope
from app.domain.errors import InteractionConflictError
from app.domain.identity import UserContext
from app.domain.interactions import ClarificationPayload
from app.domain.runs import AgentRunStatus
from app.schemas.commands import CommandRequest
from app.services.clarification_service import ClarificationService


class RecordingRunStream:
    def __init__(self) -> None:
        self.events = []

    async def publish(self, run_id, event_type, data):
        self.events.append((run_id, event_type, data))
        return f"{len(self.events)}-0"


def _run_scope(
    session: AsyncSession,
    invoker,
    *,
    stream_bridge=None,
):
    return build_run_execution_scope(
        session,
        stream_bridge=stream_bridge or MemoryStreamBridge(),
        provider_usage=SqlAlchemyProviderUsageSettlement(SessionLocal),
        settings=Settings(
            APP_MODEL_NAME="openai:gpt-test",
            DAYBOARD_PROVIDER_BUDGET_STORAGE_URL="memory://",
        ),
        executor_factory=fake_executor_factory(invoker),
    )


def _task_artifact(*, task_id: str, title: str) -> dict:
    return {
        "type": "schedule_item_result",
        "operation": "task_item_created",
        "item": {
            "kind": "task",
            "value": {
                "id": task_id,
                "row_version": 1,
                "title": title,
                "due_at": None,
                "timezone": "Asia/Shanghai",
                "reminder": None,
                "status": "open",
                "created_by_run_id": None,
                "created_at": "2026-07-20T10:00:00Z",
                "updated_at": "2026-07-20T10:00:00Z",
            },
        },
    }


async def test_two_runs_persist_complete_thread_history(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    invoked_threads: list[str] = []
    responses = iter(["已经安排。", "已经改好。"])

    async def fake_invoker(**kwargs):
        invoked_threads.append(kwargs["config"]["configurable"]["thread_id"])
        return {"messages": [AIMessage(content=next(responses))]}

    scope = _run_scope(db_session, fake_invoker)
    service = build_command_service(db_session)
    first_request = CommandRequest(message="明天八点开会")
    first = await service.create_or_get_command_run(user_context, first_request)
    await scope.coordinator.execute_for_worker(
        first.run_id, scope.driver, timezone=user_context.timezone, locale=user_context.locale
    )
    second_request = CommandRequest(message="改到后天")
    second = await service.create_or_get_command_run(
        user_context,
        second_request,
        thread_id=first.thread_id,
    )
    await scope.coordinator.execute_for_worker(
        second.run_id, scope.driver, timezone=user_context.timezone, locale=user_context.locale
    )

    messages = await build_conversation_service(db_session).list_messages(
        user_context, first.thread_id
    )

    assert second.thread_id == first.thread_id
    assert invoked_threads == [str(first.thread_id), str(first.thread_id)]
    assert [(message.role.value, message.content) for message in messages] == [
        ("user", "明天八点开会"),
        ("assistant", "已经安排。"),
        ("user", "改到后天"),
        ("assistant", "已经改好。"),
    ]


async def test_tool_message_part_is_persisted_with_final_assistant_message(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    run_stream = RecordingRunStream()

    async def fake_invoker(**kwargs):
        await kwargs["stream_sink"](
            RuntimeStreamEvent(
                mode="messages",
                data=[
                    {
                        "type": "tool",
                        "name": "create_task_item",
                        "tool_call_id": "call-1",
                        "content": (
                            '{"type":"task_item_created","task_item":{'
                            '"id":"11111111-1111-4111-8111-111111111111",'
                            '"title":"提交周报","status":"open",'
                            '"updated_at":"2026-07-20T10:00:00Z"}}'
                        ),
                        "artifact": _task_artifact(
                            task_id="11111111-1111-4111-8111-111111111111",
                            title="提交周报",
                        ),
                    },
                    {},
                ],
            )
        )
        return {"messages": [AIMessage(content="任务已创建。")]}

    scope = _run_scope(db_session, fake_invoker, stream_bridge=run_stream)
    service = build_command_service(db_session)
    request = CommandRequest(message="提醒我提交周报")
    created = await service.create_or_get_command_run(user_context, request)
    await scope.coordinator.execute_for_worker(
        created.run_id, scope.driver, timezone=user_context.timezone, locale=user_context.locale
    )

    messages = await build_conversation_service(db_session).list_messages(
        user_context, created.thread_id
    )
    assistant = messages[-1]
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        history = await client.get(f"/api/threads/{created.thread_id}/messages")

    assert assistant.content == "任务已创建。"
    assert assistant.presentation is not None
    assert assistant.presentation.kind == "dayboard.schedule-results"
    assert assistant.presentation.schema_version == 1
    parts = dayboard_presentation_parts(assistant.presentation)
    assert parts[0]["tool_call_id"] == "call-1"
    assert parts[0]["item"]["value"]["title"] == "提交周报"
    assert [event_type for _, event_type, _ in run_stream.events] == ["run_completed"]
    persisted = history.json()["items"][-1]
    assert persisted["presentation"]["payload"]["parts"] == run_stream.events[0][2]["parts"]
    assert "message_metadata" not in persisted


async def test_artifact_projection_waits_for_shared_session_transaction(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    scope = None

    async def fake_invoker(**kwargs):
        assert scope is not None
        async with scope.driver.session_lock:
            projection = asyncio.create_task(
                kwargs["stream_sink"](
                    RuntimeStreamEvent(
                        mode="messages",
                        data=[
                            {
                                "type": "tool",
                                "name": "create_task_item",
                                "tool_call_id": "concurrent-call",
                                "content": "{}",
                                "artifact": _task_artifact(
                                    task_id="33333333-3333-4333-8333-333333333333",
                                    title="并行事务保护",
                                ),
                            },
                            {},
                        ],
                    )
                )
            )
            await asyncio.sleep(0)
            assert not projection.done()
        await projection
        return {"messages": [AIMessage(content="任务已创建。")]}

    scope = _run_scope(db_session, fake_invoker)
    created = await build_command_service(db_session).create_or_get_command_run(
        user_context,
        CommandRequest(message="创建并行事务保护任务"),
    )

    await scope.coordinator.execute_for_worker(
        created.run_id, scope.driver, timezone=user_context.timezone, locale=user_context.locale
    )

    messages = await build_conversation_service(db_session).list_messages(
        user_context, created.thread_id
    )
    assert (
        dayboard_presentation_parts(messages[-1].presentation)[0]["item"]["value"]["title"]
        == "并行事务保护"
    )


async def test_cancelled_run_rejects_late_tool_message_and_failed_event(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    run_stream = RecordingRunStream()
    created = None

    async def fake_invoker(**kwargs):
        assert created is not None
        async with SessionLocal() as cancel_session:
            cancel_runs = build_run_service(cancel_session)
            run = await cancel_runs.get_run_for_update(user_context, created.run_id)
            assert run is not None
            assert await cancel_runs.mark_cancelled(user_context, run)
            await build_conversation_service(cancel_session).upsert_assistant_message(
                user_context,
                thread_id=created.thread_id,
                run_id=created.run_id,
                content="请求已取消",
                presentation=build_dayboard_presentation([]),
            )
            await cancel_session.commit()
        await kwargs["stream_sink"](
            RuntimeStreamEvent(
                mode="messages",
                data=[
                    {
                        "type": "tool",
                        "name": "create_task_item",
                        "tool_call_id": "late-call",
                        "content": (
                            '{"type":"task_item_created","task_item":{'
                            '"id":"22222222-2222-4222-8222-222222222222",'
                            '"title":"不应显示","status":"open",'
                            '"updated_at":"2026-07-20T10:00:00Z"}}'
                        ),
                        "artifact": _task_artifact(
                            task_id="22222222-2222-4222-8222-222222222222",
                            title="不应显示",
                        ),
                    },
                    {},
                ],
            )
        )
        raise RuntimeError("provider disconnected after cancellation")

    scope = _run_scope(db_session, fake_invoker, stream_bridge=run_stream)
    service = build_command_service(db_session)
    request = CommandRequest(message="创建任务")
    created = await service.create_or_get_command_run(user_context, request)

    with pytest.raises(asyncio.CancelledError):
        await scope.coordinator.execute_for_worker(
            created.run_id, scope.driver, timezone=user_context.timezone, locale=user_context.locale
        )

    messages = await build_conversation_service(db_session).list_messages(
        user_context, created.thread_id
    )
    assistant = messages[-1]

    assert assistant.content == "请求已取消"
    assert dayboard_presentation_parts(assistant.presentation) == []
    assert run_stream.events == []


async def test_clarification_outcome_is_persisted_before_terminal_stream(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    run_stream = RecordingRunStream()

    async def fake_invoker(**kwargs):
        del kwargs
        return {
            "clarification_request": {
                "question": "上午还是下午？",
                "response_kind": "single_choice",
                "options": ["上午", "下午"],
            },
            "messages": [],
        }

    scope = _run_scope(db_session, fake_invoker, stream_bridge=run_stream)
    service = build_command_service(db_session)
    created = await service.create_or_get_command_run(
        user_context,
        CommandRequest(message="明天开会"),
    )

    await scope.coordinator.execute_for_worker(
        created.run_id, scope.driver, timezone=user_context.timezone, locale=user_context.locale
    )

    runs = build_run_service(db_session)
    conversations = build_conversation_service(db_session)
    run = await runs.get_run(user_context, created.run_id)
    state = await conversations.get_state(user_context, created.thread_id)
    messages = await conversations.list_messages(user_context, created.thread_id)
    events = await runs.list_events(user_context, created.run_id)

    assert run is not None
    assert run.status == AgentRunStatus.needs_clarification
    assert state is None
    assert messages[-1].content == "上午还是下午？"
    assert messages[-1].presentation.payload["suggestions"] == ["上午", "下午"]
    assert events[-1].event_type == "message.ai"
    assert events[-2].event_type == "run.needs_clarification"
    assert events[-2].extension is None
    assert run_stream.events[-1][2]["suggestions"] == ["上午", "下午"]
    _, snapshot = await scope.coordinator.read_stream_snapshot(user_context, created.run_id)
    assert snapshot["suggestions"] == ["上午", "下午"]
    assert [event_type for _, event_type, _ in run_stream.events] == ["clarification_requested"]


async def test_pending_clarification_state_is_versioned_and_clearable(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_conversation_service(db_session)
    thread = await service.create_thread(user_context)
    run_id = uuid4()

    pending = await ClarificationService(service).set_pending(
        user_context,
        thread_id=thread.id,
        run_id=run_id,
        question="你指的是 8 点还是 10 点的会议？",
        payload=ClarificationPayload(response_kind="free_text"),
    )
    await db_session.commit()
    loaded = await service.get_state(user_context, thread.id)
    cleared = await service.clear_interaction(user_context, thread.id)
    await db_session.commit()

    assert loaded == pending
    assert pending.interaction is not None
    assert pending.interaction.source_run_id == run_id
    assert pending.interaction.payload == {"response_kind": "free_text", "candidates": []}
    assert pending.expires_at is not None
    assert pending.expires_at > datetime.now(UTC)
    assert cleared is not None
    assert cleared.interaction is None
    assert cleared.version == pending.version + 1


async def test_conversation_state_is_owner_scoped(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_conversation_service(db_session)
    thread = await service.create_thread(user_context)
    await ClarificationService(service).set_pending(
        user_context,
        thread_id=thread.id,
        run_id=uuid4(),
        question="哪一个？",
        payload=ClarificationPayload(response_kind="free_text"),
    )
    await db_session.commit()
    other_context = UserContext(
        user_id=uuid4(),
        timezone=user_context.timezone,
        locale=user_context.locale,
    )

    try:
        await service.get_state(other_context, thread.id)
    except LookupError:
        pass
    else:
        raise AssertionError("Another owner must not read conversation state")


async def test_pending_interaction_can_only_be_consumed_once_concurrently(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_conversation_service(db_session)
    thread = await service.create_thread(user_context)
    pending = await ClarificationService(service).set_pending(
        user_context,
        thread_id=thread.id,
        run_id=uuid4(),
        question="选择哪一个？",
        payload=ClarificationPayload(response_kind="free_text"),
    )
    await db_session.commit()

    async def consume() -> bool:
        async with SessionLocal() as session:
            contender = build_conversation_service(session)
            try:
                await contender.consume_interaction(
                    user_context,
                    thread_id=thread.id,
                    expected_version=pending.version,
                )
                await session.commit()
                return True
            except InteractionConflictError:
                await session.rollback()
                return False

    results = await asyncio.gather(consume(), consume())

    assert sorted(results) == [False, True]
    async with SessionLocal() as verification_session:
        consumed = await build_conversation_service(verification_session).get_state(
            user_context,
            thread.id,
        )
    assert consumed is not None
    assert consumed.interaction is None
    assert consumed.version == pending.version + 1
