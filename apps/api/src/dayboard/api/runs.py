from __future__ import annotations

import json
from collections.abc import AsyncIterator
from uuid import UUID

import structlog
from dayboard.domain.identity import UserContext
from dayboard.domain.runs import AgentRun, AgentRunEvent
from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse
from north import RuntimeStreamEvent
from north.runtime import END_SENTINEL, HEARTBEAT_SENTINEL, REPLAY_GAP_EVENT, StreamBridge
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.agent.presentation import project_runtime_stream_event
from dayboard.api.auth import get_user_context
from dayboard.api.dependencies import get_command_dispatcher, get_stream_bridge
from dayboard.api.errors import ApiProblem
from dayboard.app.command_dispatcher import RedisCommandDispatcher
from dayboard.app.conversation_presentations import (
    build_dayboard_presentation,
    dayboard_presentation_parts,
)
from dayboard.composition.platform import (
    build_conversation_service,
    build_platform_services,
    build_run_service,
)
from dayboard.db.session import get_session

router = APIRouter()
logger = structlog.get_logger(__name__)


TERMINAL_RUN_EVENTS = {
    "run_completed",
    "run_failed",
    "run_cancelled",
    "clarification_requested",
}


EXPOSED_RUN_EVENTS = TERMINAL_RUN_EVENTS | {
    "run_created",
    "run_started",
    "tool_call_started",
    "tool_call_completed",
    "tool_call_error",
}


def _terminal_stream_event(
    run: AgentRun,
    *,
    parts: list[dict] | None = None,
) -> tuple[str, dict] | None:
    event_type = {
        "completed": "run_completed",
        "needs_clarification": "clarification_requested",
        "failed": "run_failed",
        "cancelled": "run_cancelled",
    }.get(run.status.value)
    return (
        (event_type, {"content": run.last_ai_message, "parts": parts or []}) if event_type else None
    )


@router.get("/api/runs/{run_id}", response_model=AgentRun)
async def get_run(
    run_id: UUID,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> AgentRun:
    run = await build_run_service(session).get_run(user_context, run_id)
    if run is None:
        raise ApiProblem(status_code=404, code="RUN_NOT_FOUND", message="Run not found")
    return run


@router.get("/api/threads/{thread_id}/active-run", response_model=AgentRun | None)
async def get_active_thread_run(
    thread_id: UUID,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> AgentRun | None:
    try:
        await build_conversation_service(session).require_thread(user_context, thread_id)
    except LookupError as exc:
        raise ApiProblem(
            status_code=404,
            code="THREAD_NOT_FOUND",
            message="Conversation thread not found",
        ) from exc
    return await build_run_service(session).get_active_thread_run(user_context, thread_id)


@router.post("/api/runs/{run_id}/cancel", response_model=AgentRun)
async def cancel_run(
    run_id: UUID,
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
    stream_bridge: StreamBridge = Depends(get_stream_bridge),
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> AgentRun:
    platform = build_platform_services(session)
    service = platform.runs
    run = await service.get_run_for_update(user_context, run_id)
    if run is None:
        raise ApiProblem(status_code=404, code="RUN_NOT_FOUND", message="Run not found")
    transitioned = await service.mark_cancelled(
        user_context,
        run,
        event_content="请求已取消",
    )
    parts: list[dict] = []
    if transitioned:
        conversations = platform.conversations
        existing_message = await conversations.get_assistant_message_for_run(user_context, run.id)
        parts = dayboard_presentation_parts(
            existing_message.presentation if existing_message is not None else None
        )
        await conversations.upsert_assistant_message(
            user_context,
            thread_id=run.thread_id,
            run_id=run.id,
            content="请求已取消",
            presentation=build_dayboard_presentation(parts),
        )
    await platform.unit_of_work.commit()
    if transitioned:
        try:
            await stream_bridge.publish(
                str(run.id),
                "run_cancelled",
                {
                    "content": "请求已取消",
                    "parts": parts,
                },
            )
        except Exception:
            logger.warning(
                "dayboard.run_stream.cancel_publish_failed",
                run_id=str(run.id),
                exc_info=True,
            )
    try:
        await dispatcher.cancel(run_id)
    except Exception:
        pass
    cancelled = await service.get_run(user_context, run_id)
    if cancelled is None:
        raise ApiProblem(status_code=404, code="RUN_NOT_FOUND", message="Run not found")
    return cancelled


@router.get("/api/runs/{run_id}/events", response_model=list[AgentRunEvent])
async def get_run_events(
    run_id: UUID,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> list[AgentRunEvent]:
    service = build_run_service(session)
    if await service.get_run(user_context, run_id) is None:
        raise ApiProblem(status_code=404, code="RUN_NOT_FOUND", message="Run not found")
    return await service.list_events(user_context, run_id)


@router.get("/api/runs/{run_id}/events/stream")
async def stream_run_events(
    run_id: UUID,
    request: Request,
    last_event_id: str | None = Header(
        default=None,
        alias="Last-Event-ID",
        pattern=r"^\d{1,20}-\d{1,20}$",
        max_length=41,
    ),
    stream_bridge: StreamBridge = Depends(get_stream_bridge),
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> StreamingResponse:
    service = build_run_service(session)
    run = await service.get_run(user_context, run_id)
    if run is None:
        raise ApiProblem(status_code=404, code="RUN_NOT_FOUND", message="Run not found")

    async def event_stream() -> AsyncIterator[str]:
        async def terminal_event(current_run: AgentRun) -> tuple[str, dict] | None:
            if current_run.status.value not in {
                "completed",
                "needs_clarification",
                "failed",
                "cancelled",
            }:
                return None
            assistant = await build_conversation_service(session).get_assistant_message_for_run(
                user_context, run_id
            )
            parts = dayboard_presentation_parts(
                assistant.presentation if assistant is not None else None
            )
            return _terminal_stream_event(current_run, parts=parts)

        terminal = await terminal_event(run)
        if terminal is not None:
            event_type, data = terminal
            yield (f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n")
            return

        async for entry in stream_bridge.subscribe(
            str(run_id),
            last_event_id=last_event_id,
        ):
            if await request.is_disconnected():
                return
            if entry == HEARTBEAT_SENTINEL:
                session.expire_all()
                latest = await service.get_run(user_context, run_id)
                terminal = await terminal_event(latest) if latest is not None else None
                if terminal is not None:
                    event_type, data = terminal
                    yield (f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n")
                    return
                yield ": keep-alive\n\n"
                continue
            if entry == END_SENTINEL:
                yield "event: end\ndata: {}\n\n"
                return
            if entry.event == REPLAY_GAP_EVENT:
                logger.warning(
                    "dayboard.run_stream.replay_gap",
                    run_id=str(run_id),
                    first_available_event_id=entry.data.get("first_available_event_id"),
                )
                yield "event: stream_replay_gap\ndata: {}\n\n"
                continue

            projected = None
            if entry.event == "messages-tuple":
                projected = project_runtime_stream_event(
                    RuntimeStreamEvent(
                        mode="messages",
                        data=entry.data,
                        namespace=entry.namespace,
                    )
                )
                if projected is None:
                    continue
                yield (
                    f"id: {entry.id}\n"
                    f"event: {projected.event_type}\n"
                    "data: "
                    f"{json.dumps(projected.data, ensure_ascii=False, separators=(',', ':'))}\n\n"
                )
                continue
            if entry.event not in EXPOSED_RUN_EVENTS:
                continue
            yield (
                f"id: {entry.id}\n"
                f"event: {entry.event}\n"
                "data: "
                f"{json.dumps(entry.data, ensure_ascii=False, separators=(',', ':'))}\n\n"
            )
            if entry.event in TERMINAL_RUN_EVENTS:
                return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
