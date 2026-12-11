from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.composition.conversation_and_runs import build_run_service
from dayboard.app.clarifications import ClarificationService
from dayboard.app.conversation_presentations import build_dayboard_presentation
from dayboard.composition.conversation_and_runs import build_conversation_service
from dayboard.api.dependencies import get_command_dispatcher
from dayboard.domain.identity import UserContext
from dayboard.domain.runs import AgentRunStatus
from dayboard.api.auth import get_user_context
from dayboard.db.run_repositories import AgentRunEventRepository, AgentRunRepository
from dayboard.db.models import ConversationThreadRow
from dayboard.domain.conversations import ConversationRole
from dayboard.domain.interactions import (
    CalendarEntryChoiceCandidate,
    CalendarEntryChoiceOption,
    CalendarEntryChoicePresentation,
    ClarificationPayload,
    SuggestedChoiceCandidate,
    SuggestedChoiceOption,
    SuggestedChoicePresentation,
    TaskItemChoiceCandidate,
    TaskItemChoiceOption,
    TaskItemChoicePresentation,
)


@pytest.mark.parametrize("key", ["", "x" * 201])
@pytest.mark.parametrize("endpoint", ["command-runs", "thread-command", "clarification"])
async def test_command_endpoints_reject_invalid_idempotency_keys(
    api_app: FastAPI, key: str, endpoint: str,
) -> None:
    path = "/api/command-runs"
    body = {"message": "明天开会"}
    if endpoint == "thread-command":
        path = f"/api/threads/{uuid4()}/command-runs"
    elif endpoint == "clarification":
        path = f"/api/threads/{uuid4()}/clarification-responses"
        body = {"state_version": 1, "option_key": "candidate_1"}
    async with AsyncClient(transport=ASGITransport(app=api_app), base_url="http://test") as client:
        response = await client.post(path, headers={"Idempotency-Key": key}, json=body)
    assert response.status_code == 422
    assert api_app.state.test_command_dispatcher.started == []


async def _create_run(
    session: AsyncSession,
    context: UserContext,
    service,
    message: str,
):
    thread = await build_conversation_service(session).create_thread(context)
    return await service.create_run(
        context,
        thread_id=thread.id,
        first_human_message=message,
    )


async def test_create_background_command_run_returns_before_execution(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/command-runs",
            json={"message": "安排明天上午九点的项目会议"},
        )

    body = response.json()
    events = await AgentRunEventRepository(db_session).list_for_run(
        user_context,
        UUID(body["run_id"]),
    )
    run = await build_run_service(db_session).get_run(
        user_context,
        UUID(body["run_id"]),
    )
    dispatcher = api_app.state.test_command_dispatcher

    assert response.status_code == 202
    assert body["status"] == "queued"
    assert body["thread_id"]
    assert [event.event_type for event in events] == ["run.created", "message.human"]
    assert dispatcher.started == [UUID(body["run_id"])]
    assert run is not None
    assert run.first_human_message == "安排明天上午九点的项目会议"


async def test_thread_command_persists_user_message_once(
    api_app: FastAPI,
) -> None:
    headers = {"Idempotency-Key": "thread-message-1"}
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        thread_response = await client.post("/api/threads", json={"title": "工作安排"})
        thread_id = thread_response.json()["id"]
        first = await client.post(
            f"/api/threads/{thread_id}/command-runs",
            headers=headers,
            json={"message": "明天上午开会"},
        )
        repeated = await client.post(
            f"/api/threads/{thread_id}/command-runs",
            headers=headers,
            json={"message": "明天上午开会"},
        )
        messages = await client.get(f"/api/threads/{thread_id}/messages")

    assert thread_response.status_code == 201
    assert first.status_code == 202
    assert repeated.json() == first.json()
    assert first.json()["thread_id"] == thread_id
    assert [(message["role"], message["content"]) for message in messages.json()["items"]] == [
        ("user", "明天上午开会")
    ]


async def test_primary_conversation_is_stable_for_the_owner(api_app: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        first = await client.put("/api/conversation")
        second = await client.put("/api/conversation")
        isolated = await client.post("/api/threads", json={"title": "验收隔离"})

    assert first.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert first.json()["status"] == "active"
    assert first.json()["is_primary"] is True
    assert isolated.json()["id"] != first.json()["id"]
    assert isolated.json()["status"] == "active"
    assert isolated.json()["is_primary"] is False


async def test_archived_thread_rejects_new_commands(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    conversations = build_conversation_service(db_session)
    thread = await conversations.create_thread(user_context)
    await db_session.execute(
        update(ConversationThreadRow)
        .where(ConversationThreadRow.id == thread.id)
        .values(status="archived")
    )
    await db_session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            f"/api/threads/{thread.id}/command-runs",
            json={"message": "不应创建新的 Run"},
        )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "THREAD_ARCHIVED"
    assert api_app.state.test_command_dispatcher.started == []


async def test_conversation_messages_use_stable_cursor_pagination(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    conversations = build_conversation_service(db_session)
    thread = await conversations.get_or_create_primary_thread(user_context)
    for index in range(35):
        run = await AgentRunRepository(db_session).create(
            user_context,
            thread_id=thread.id,
            status=AgentRunStatus.completed,
            first_human_message=f"历史消息 {index + 1}",
        )
        await conversations.append_message(
            user_context,
            thread_id=thread.id,
            run_id=run.id,
            role=ConversationRole.user,
            content=f"历史消息 {index + 1}",
        )
    await db_session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        latest = await client.get(f"/api/threads/{thread.id}/messages?limit=30")
        older = await client.get(
            f"/api/threads/{thread.id}/messages",
            params={"limit": 30, "before": latest.json()["next_cursor"]},
        )

    latest_body = latest.json()
    older_body = older.json()
    assert latest.status_code == 200
    assert len(latest_body["items"]) == 30
    assert latest_body["next_cursor"] is not None
    assert len(older_body["items"]) == 5
    assert older_body["next_cursor"] is None
    assert {item["id"] for item in latest_body["items"]}.isdisjoint(
        item["id"] for item in older_body["items"]
    )


async def test_thread_rejects_a_second_active_run_and_allows_next_after_completion(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        thread = await client.post("/api/threads", json={"title": "工作安排"})
        thread_id = thread.json()["id"]
        first = await client.post(
            f"/api/threads/{thread_id}/command-runs",
            json={"message": "创建明天的会议"},
        )
        second = await client.post(
            f"/api/threads/{thread_id}/command-runs",
            json={"message": "再创建一个任务"},
        )

        runs = build_run_service(db_session)
        first_row = await runs.get_run(user_context, UUID(first.json()["run_id"]))
        assert first_row is not None
        await runs.mark_running(user_context, first_row)
        await runs.mark_completed(user_context, first_row, result_message="会议已创建")
        await db_session.commit()

        third = await client.post(
            f"/api/threads/{thread_id}/command-runs",
            json={"message": "再创建一个任务"},
        )
        messages = await client.get(f"/api/threads/{thread_id}/messages")

    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "COMMAND_ALREADY_IN_PROGRESS"
    assert second.json()["error"]["request_id"].startswith("req_")
    assert third.status_code == 202
    assert [message["content"] for message in messages.json()["items"]] == [
        "创建明天的会议",
        "再创建一个任务",
    ]


async def test_active_thread_run_can_be_resumed_until_it_finishes(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        thread = await client.post("/api/threads", json={})
        thread_id = thread.json()["id"]
        created = await client.post(
            f"/api/threads/{thread_id}/command-runs",
            json={"message": "创建明天的会议"},
        )
        active = await client.get(f"/api/threads/{thread_id}/active-run")

        runs = build_run_service(db_session)
        run = await runs.get_run(user_context, UUID(created.json()["run_id"]))
        assert run is not None
        await runs.mark_running(user_context, run)
        await runs.mark_completed(user_context, run, result_message="会议已创建")
        await db_session.commit()

        finished = await client.get(f"/api/threads/{thread_id}/active-run")

    assert active.status_code == 200
    assert active.json()["id"] == created.json()["run_id"]
    assert active.json()["status"] == "queued"
    assert finished.status_code == 200
    assert finished.json() is None


async def test_active_thread_run_is_owner_scoped(
    api_app: FastAPI,
    user_context: UserContext,
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        thread = await client.post("/api/threads", json={})
        thread_id = thread.json()["id"]
        api_app.dependency_overrides[get_user_context] = lambda: UserContext(
            user_id=uuid4(),
            timezone=user_context.timezone,
            locale=user_context.locale,
        )
        response = await client.get(f"/api/threads/{thread_id}/active-run")

    assert response.status_code == 404


async def test_thread_routes_are_user_scoped(
    api_app: FastAPI,
    user_context: UserContext,
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        created = await client.post("/api/threads", json={})
        thread_id = created.json()["id"]
        api_app.dependency_overrides[get_user_context] = lambda: UserContext(
            user_id=uuid4(),
            timezone=user_context.timezone,
            locale=user_context.locale,
        )
        messages = await client.get(f"/api/threads/{thread_id}/messages")
        command = await client.post(
            f"/api/threads/{thread_id}/command-runs",
            json={"message": "不能访问"},
        )

    assert messages.status_code == 404
    assert command.status_code == 404


@pytest.mark.parametrize("kind", ["calendar", "task"])
async def test_structured_clarification_choice_creates_trusted_follow_up_run(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
    kind: str,
) -> None:
    conversations = build_conversation_service(db_session)
    thread = await conversations.create_thread(user_context, title="工作安排")
    source_run_id = uuid4()
    entry_id = uuid4()
    pending = await ClarificationService(conversations).set_pending(
        user_context,
        thread_id=thread.id,
        run_id=source_run_id,
        question="你想修改哪一个日程？",
        payload=ClarificationPayload(
            response_kind="calendar_choice",
            candidates=[
                CalendarEntryChoiceCandidate(
                    key="candidate_1",
                    id=entry_id,
                    row_version=3,
                    title="产品会议",
                    timing_kind="timed",
                    start_time="2026-07-12T15:00:00+08:00",
                    end_time="2026-07-12T16:00:00+08:00",
                    timezone="Asia/Shanghai",
                    status="scheduled",
                )
            ],
            presentation=CalendarEntryChoicePresentation(
                options=[
                    CalendarEntryChoiceOption(
                        key="candidate_1",
                        title="产品会议",
                        timing_kind="timed",
                        start_time="2026-07-12T15:00:00+08:00",
                        end_time="2026-07-12T16:00:00+08:00",
                        timezone="Asia/Shanghai",
                    )
                ]
            ),
        ) if kind == "calendar" else ClarificationPayload(
            response_kind="task_choice",
            candidates=[TaskItemChoiceCandidate(
                key="candidate_1", id=entry_id, row_version=3, title="产品会议", status="open",
            )],
            presentation=TaskItemChoicePresentation(options=[TaskItemChoiceOption(
                key="candidate_1", title="产品会议", status="open",
            )]),
        ),
    )
    await db_session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        public_state = await client.get(f"/api/threads/{thread.id}/state")
        headers = {"Idempotency-Key": "choose-calendar-entry-1"}
        response = await client.post(
            f"/api/threads/{thread.id}/clarification-responses",
            headers=headers,
            json={"state_version": pending.version, "option_key": "candidate_1"},
        )
        repeated = await client.post(
            f"/api/threads/{thread.id}/clarification-responses",
            headers=headers,
            json={"state_version": pending.version, "option_key": "candidate_1"},
        )
        conflicting_retry = await client.post(
            f"/api/threads/{thread.id}/clarification-responses",
            headers={"Idempotency-Key": "choose-calendar-entry-2"},
            json={"state_version": pending.version, "option_key": "candidate_1"},
        )
        messages = await client.get(f"/api/threads/{thread.id}/messages")
        state = await client.get(f"/api/threads/{thread.id}/state")

    dispatcher = api_app.state.test_command_dispatcher
    queued_run = await build_run_service(db_session).get_run(
        user_context,
        UUID(response.json()["run_id"]),
    )
    public_body = public_state.json()
    assert "candidates" not in public_body["interaction"]["payload"]
    assert str(entry_id) not in public_state.text
    assert "row_version" not in public_state.text
    assert public_body["interaction"]["payload"]["presentation"]["options"][0]["key"] == (
        "candidate_1"
    )
    assert response.status_code == 202
    assert repeated.json() == response.json()
    assert conflicting_retry.status_code == 409
    assert response.json()["thread_id"] == str(thread.id)
    assert queued_run is not None
    execution_input = await AgentRunEventRepository(db_session).get_execution_input_for_run(
        user_context,
        queued_run.id,
    )
    assert execution_input is not None
    assert execution_input.content is not None
    assert str(entry_id) in execution_input.content
    if kind == "calendar":
        assert '"local_start": "2026-07-12T15:00"' in execution_input.content
    else:
        assert "server-validated task candidate" in execution_input.content
        assert '"status": "open"' in execution_input.content
    assert '"row_version": 3' in execution_input.content
    assert '"start_time"' not in execution_input.content
    assert "Asia/Shanghai" not in execution_input.content
    assert messages.json()["items"][-1]["content"].startswith("选择“产品会议")
    assert str(entry_id) not in messages.json()["items"][-1]["content"]
    assert len(dispatcher.started) == 1
    assert state.json() is None


async def test_structured_clarification_rejects_stale_state_version(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    conversations = build_conversation_service(db_session)
    thread = await conversations.create_thread(user_context)
    pending = await ClarificationService(conversations).set_pending(
        user_context,
        thread_id=thread.id,
        run_id=uuid4(),
        question="选择一个日程",
        payload=ClarificationPayload(
            response_kind="single_choice",
            candidates=[
                SuggestedChoiceCandidate(
                    key="candidate_1",
                    value="上午 9 点",
                    label="上午 9 点",
                )
            ],
            presentation=SuggestedChoicePresentation(
                options=[SuggestedChoiceOption(key="candidate_1", label="上午 9 点")]
            ),
        ),
    )
    await db_session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            f"/api/threads/{thread.id}/clarification-responses",
            json={"state_version": pending.version + 1, "option_key": "candidate_1"},
        )

    assert response.status_code == 409
    assert "changed" in response.json()["error"]["message"]


async def test_health_checks_database_redis_and_worker(api_app: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["database"] == "ok"
    assert response.json()["redis"] == "ok"
    assert response.json()["worker"] == "ok"


async def test_get_queued_run_and_events_after_creation(api_app: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        create_response = await client.post(
            "/api/command-runs",
            json={"message": "帮我安排一下明天的事情"},
        )
        run_id = create_response.json()["run_id"]

        run_response = await client.get(f"/api/runs/{run_id}")
        events_response = await client.get(f"/api/runs/{run_id}/events")

    assert run_response.status_code == 200
    assert run_response.json()["status"] == "queued"
    assert [event["event_type"] for event in events_response.json()] == [
        "run.created",
        "message.human",
    ]


async def test_command_run_creation_is_idempotent(api_app: FastAPI) -> None:
    headers = {"Idempotency-Key": "create-meeting-1"}
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        first = await client.post(
            "/api/command-runs",
            headers=headers,
            json={"message": "安排会议"},
        )
        second = await client.post(
            "/api/command-runs",
            headers=headers,
            json={"message": "安排会议"},
        )

    dispatcher = api_app.state.test_command_dispatcher
    assert first.status_code == 202
    assert second.status_code == 202
    assert second.json() == first.json()
    assert len(dispatcher.started) == 1


async def test_idempotency_key_rejects_different_request(api_app: FastAPI) -> None:
    headers = {"Idempotency-Key": "create-meeting-2"}
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        first = await client.post(
            "/api/command-runs",
            headers=headers,
            json={"message": "安排会议"},
        )
        conflict = await client.post(
            "/api/command-runs",
            headers=headers,
            json={"message": "安排任务"},
        )

    assert first.status_code == 202
    assert conflict.status_code == 409


async def test_queue_failure_marks_persisted_run_failed(api_app: FastAPI) -> None:
    class FailingDispatcher:
        def __init__(self) -> None:
            self.run_id = None

        async def enqueue(self, run_id) -> None:
            self.run_id = run_id
            raise ConnectionError("redis unavailable")

    dispatcher = FailingDispatcher()
    api_app.dependency_overrides[get_command_dispatcher] = lambda: dispatcher

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.post(
            "/api/command-runs",
            json={"message": "安排会议"},
        )
        run_response = await client.get(f"/api/runs/{dispatcher.run_id}")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "COMMAND_QUEUE_UNAVAILABLE"
    assert response.json()["error"]["details"]["run_id"] == str(dispatcher.run_id)
    assert run_response.json()["status"] == "failed"
    assert run_response.json()["last_ai_message"] == "redis unavailable"


async def test_cancel_queued_run_is_persisted_and_dispatched(api_app: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        created = await client.post(
            "/api/command-runs",
            json={"message": "安排会议"},
        )
        run_id = created.json()["run_id"]
        cancelled = await client.post(f"/api/runs/{run_id}/cancel")
        events = await client.get(f"/api/runs/{run_id}/events")

    dispatcher = api_app.state.test_command_dispatcher
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert [event["event_type"] for event in events.json()] == [
        "run.created",
        "message.human",
        "run.cancelled",
        "message.ai",
    ]
    assert dispatcher.cancelled == [UUID(run_id)]


async def test_cancel_terminal_run_does_not_overwrite_status(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_run_service(db_session)
    run = await _create_run(db_session, user_context, service, "安排会议")
    await service.mark_running(user_context, run)
    await service.mark_completed(user_context, run, result_message="已安排")
    await db_session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.post(f"/api/runs/{run.id}/cancel")
        events = await client.get(f"/api/runs/{run.id}/events")

    assert response.json()["status"] == "completed"
    assert [event["event_type"] for event in events.json()] == [
        "run.created",
        "run.started",
        "run.completed",
    ]


async def test_stream_run_events_returns_terminal_run_state(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    runs = build_run_service(db_session)
    run = await _create_run(db_session, user_context, runs, "安排会议")
    await runs.mark_running(user_context, run)
    await runs.mark_needs_clarification(user_context, run, question="几点开始？")
    await build_conversation_service(db_session).upsert_assistant_message(
        user_context,
        thread_id=run.thread_id,
        run_id=run.id,
        content="几点开始？",
        presentation=build_dayboard_presentation(
            [
                {
                    "tool_call_id": "call-1",
                    "operation": "task_item_created",
                    "item": {
                        "kind": "task",
                        "value": {
                            "id": "11111111-1111-4111-8111-111111111111",
                            "row_version": 1,
                            "title": "提交周报",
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
            ]
        ),
    )
    await db_session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.get(f"/api/runs/{run.id}/events/stream")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "event: clarification_requested\n" in response.text
    assert '"content": "几点开始？"' in response.text
    assert '"tool_call_id": "call-1"' in response.text


async def test_stream_run_events_returns_not_found(api_app: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.get(f"/api/runs/{uuid4()}/events/stream")

    assert response.status_code == 404


async def test_stream_run_events_forwards_live_structured_messages(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    runs = build_run_service(db_session)
    run = await _create_run(db_session, user_context, runs, "创建任务")
    await runs.mark_running(user_context, run)
    await db_session.commit()
    stream_bridge = api_app.state.test_stream_bridge
    await stream_bridge.publish(
        str(run.id),
        "messages-tuple",
        [
            {
                "type": "tool",
                "name": "create_task_item",
                "tool_call_id": "call-1",
                "content": {
                    "type": "task_item_created",
                        "task_item": {
                            "id": "11111111-1111-4111-8111-111111111111",
                            "row_version": 1,
                            "title": "提交周报",
                            "status": "open",
                    },
                },
                "artifact": {
                    "type": "schedule_item_result",
                    "operation": "task_item_created",
                    "item": {
                        "kind": "task",
                            "value": {
                                "id": "11111111-1111-4111-8111-111111111111",
                                "row_version": 1,
                                "title": "提交周报",
                            "due_at": None,
                            "timezone": "Asia/Shanghai",
                            "reminder": None,
                            "status": "open",
                            "created_by_run_id": str(run.id),
                            "created_at": "2026-07-20T10:00:00Z",
                            "updated_at": "2026-07-20T10:00:00Z",
                        },
                    },
                },
            },
            {},
        ],
    )
    await stream_bridge.publish(
        str(run.id), "run_completed", {"content": "任务已创建。"}
    )

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.get(f"/api/runs/{run.id}/events/stream")

    assert response.status_code == 200
    assert "id: 1-0\nevent: schedule_item_result\n" in response.text
    assert '"tool_call_id":"call-1"' in response.text
    assert "id: 2-0\nevent: run_completed\n" in response.text


async def test_stream_run_events_drops_unprojected_canonical_and_raw_errors(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    runs = build_run_service(db_session)
    run = await _create_run(db_session, user_context, runs, "执行内部工具")
    await runs.mark_running(user_context, run)
    await db_session.commit()
    stream_bridge = api_app.state.test_stream_bridge
    await stream_bridge.publish(
        str(run.id),
        "messages-tuple",
        [
            {
                "type": "tool",
                "name": "internal_admin_tool",
                "tool_call_id": "secret-call",
                "content": {"credential": "must-not-leak"},
            },
            {},
        ],
    )
    await stream_bridge.publish(
        str(run.id),
        "error",
        {"message": "provider secret", "error_type": "InternalError"},
    )
    await stream_bridge.publish(
        str(run.id), "run_failed", {"content": "请求没有成功。"}
    )

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.get(f"/api/runs/{run.id}/events/stream")

    assert response.status_code == 200
    assert "must-not-leak" not in response.text
    assert "provider secret" not in response.text
    assert "event: run_failed\n" in response.text


async def test_stream_run_events_resumes_from_last_event_id_header(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    runs = build_run_service(db_session)
    run = await _create_run(db_session, user_context, runs, "继续事件流")
    await runs.mark_running(user_context, run)
    await db_session.commit()
    stream_bridge = api_app.state.test_stream_bridge
    await stream_bridge.publish(str(run.id), "run_started", {"content": "开始"})
    await stream_bridge.publish(
        str(run.id), "run_completed", {"content": "完成"}
    )

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            f"/api/runs/{run.id}/events/stream",
            headers={"Last-Event-ID": "1-0"},
        )

    assert response.status_code == 200
    assert "event: run_started\n" not in response.text
    assert "id: 2-0\nevent: run_completed\n" in response.text


async def test_stream_run_events_rejects_invalid_last_event_id(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_run_service(db_session)
    run = await _create_run(db_session, user_context, service, "无效游标")
    await db_session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.get(
            f"/api/runs/{run.id}/events/stream",
            headers={"Last-Event-ID": "not-a-redis-id"},
        )

    assert response.status_code == 422


async def test_stream_run_events_ignores_live_cursor_for_terminal_run(
    api_app: FastAPI,
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    runs = build_run_service(db_session)
    run = await _create_run(db_session, user_context, runs, "安排会议")
    await runs.mark_running(user_context, run)
    await runs.mark_completed(user_context, run, result_message="已安排")
    await db_session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=api_app),
        base_url="http://test",
    ) as client:
        response = await client.get(f"/api/runs/{run.id}/events/stream?after=99-0")

    assert response.status_code == 200
    assert "event: run_completed\n" in response.text
    assert '"content": "已安排"' in response.text
