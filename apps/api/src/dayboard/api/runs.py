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

from dayboard.agent.presentation import project_runtime_stream_event
from dayboard.api.auth import get_user_context
from dayboard.api.dependencies import get_command_dispatcher, get_stream_bridge
from dayboard.integrations.redis_command_dispatcher import RedisCommandDispatcher
from dayboard.composition.http import RunDep, RunLifecycleDep
from dayboard.domain.errors import RunNotFoundError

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


@router.get("/api/runs/{run_id}", response_model=AgentRun)
async def get_run(
    run_id: UUID,
    service: RunDep,
    user_context: UserContext = Depends(get_user_context),
) -> AgentRun:
    return await service.require_run(user_context, run_id)


@router.get("/api/threads/{thread_id}/active-run", response_model=AgentRun | None)
async def get_active_thread_run(
    thread_id: UUID,
    service: RunLifecycleDep,
    user_context: UserContext = Depends(get_user_context),
) -> AgentRun | None:
    return await service.get_active_thread_run(user_context, thread_id)


@router.post("/api/runs/{run_id}/cancel", response_model=AgentRun)
async def cancel_run(
    run_id: UUID,
    service: RunLifecycleDep,
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
    stream_bridge: StreamBridge = Depends(get_stream_bridge),
    user_context: UserContext = Depends(get_user_context),
) -> AgentRun:
    return await service.cancel(
        user_context,
        run_id,
        publish=stream_bridge.publish,
        abort_queued_job=dispatcher.cancel,
    )


@router.get("/api/runs/{run_id}/events", response_model=list[AgentRunEvent])
async def get_run_events(
    run_id: UUID,
    service: RunDep,
    user_context: UserContext = Depends(get_user_context),
) -> list[AgentRunEvent]:
    await service.require_run(user_context, run_id)
    return await service.list_events(user_context, run_id)


@router.get("/api/runs/{run_id}/events/stream")
async def stream_run_events(
    run_id: UUID,
    request: Request,
    service: RunLifecycleDep,
    last_event_id: str | None = Header(
        default=None,
        alias="Last-Event-ID",
        pattern=r"^\d{1,20}-\d{1,20}$",
        max_length=41,
    ),
    stream_bridge: StreamBridge = Depends(get_stream_bridge),
    user_context: UserContext = Depends(get_user_context),
) -> StreamingResponse:
    async def read_run_and_terminal_event() -> tuple[AgentRun | None, str | None]:
        run, parts = await service.read_stream_snapshot(user_context, run_id)
        if run is None:
            return None, None
        event_type = {
            "completed": "run_completed",
            "needs_clarification": "clarification_requested",
            "failed": "run_failed",
            "cancelled": "run_cancelled",
        }.get(run.status.value)
        if event_type is None:
            return run, None
        data = {"content": run.last_ai_message, "parts": parts}
        return run, f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    run, initial_terminal_event = await read_run_and_terminal_event()
    if run is None:
        raise RunNotFoundError("Run not found")

    async def event_stream() -> AsyncIterator[str]:
        if initial_terminal_event is not None:
            yield initial_terminal_event
            return

        async for entry in stream_bridge.subscribe(
            str(run_id),
            last_event_id=last_event_id,
        ):
            if await request.is_disconnected():
                return
            if entry == HEARTBEAT_SENTINEL:
                _, terminal_event = await read_run_and_terminal_event()
                if terminal_event is not None:
                    yield terminal_event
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
