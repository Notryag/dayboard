from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from dayboard.domain.identity import UserContext
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession


class TestCommandDispatcher:
    def __init__(self) -> None:
        self.started: list[UUID] = []
        self.cancelled: list[UUID] = []

    async def enqueue(self, run_id: UUID) -> None:
        self.started.append(run_id)

    async def cancel(self, run_id: UUID) -> bool:
        self.cancelled.append(run_id)
        return True

    async def health(self) -> dict[str, bool]:
        return {"redis": True, "worker": True}


class TestStreamBridge:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    async def publish(
        self,
        run_id: str,
        event_type: str,
        data: dict,
        *,
        namespace: tuple[str, ...] = (),
    ) -> None:
        del namespace
        self.events.append((run_id, event_type, data))

    async def publish_end(self, run_id: str) -> None:
        self.events.append((run_id, "__end__", {}))

    async def subscribe(self, run_id: str, *, last_event_id=None, heartbeat_interval=15):
        from north.runtime import END_SENTINEL, StreamEvent

        del heartbeat_interval
        after_index = int((last_event_id or "0-0").split("-", 1)[0])
        for index, (candidate_run_id, event_type, data) in enumerate(self.events, start=1):
            if candidate_run_id != run_id or index <= after_index:
                continue
            if event_type == "__end__":
                yield END_SENTINEL
                return
            yield StreamEvent(
                id=f"{index}-0",
                event=event_type,
                data=data,
            )

    async def cleanup(self, run_id: str, *, delay: float = 0) -> None:
        del run_id, delay


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    from dayboard.db.models import (
        AgentRunEventRow,
        AgentRunRow,
        CalendarEntryRow,
        ConversationStateRow,
        ConversationThreadRow,
        ExternalIdentityRow,
        IdempotencyKeyRow,
        PasswordResetTokenRow,
        ProviderUsageRecordRow,
        ReminderDeliveryRow,
        TaskItemRow,
        UserCredentialRow,
        UserProfileRow,
        UserRow,
        UserSessionRow,
        VoiceTranscriptRow,
    )
    from dayboard.db.session import SessionLocal

    rows_to_clear = (
        PasswordResetTokenRow,
        UserSessionRow,
        ExternalIdentityRow,
        UserCredentialRow,
        UserProfileRow,
        UserRow,
        ReminderDeliveryRow,
        ConversationStateRow,
        ProviderUsageRecordRow,
        AgentRunEventRow,
        IdempotencyKeyRow,
        AgentRunRow,
        ConversationThreadRow,
        CalendarEntryRow,
        TaskItemRow,
        VoiceTranscriptRow,
    )
    async with SessionLocal() as session:

        async def clear_rows() -> None:
            await session.rollback()
            for row in rows_to_clear:
                await session.execute(delete(row))
            await session.commit()

        await clear_rows()
        try:
            yield session
        finally:
            await clear_rows()


@pytest.fixture
async def api_app(db_session: AsyncSession, user_context: UserContext):
    from dayboard.api.auth import get_user_context
    from dayboard.api.dependencies import (
        get_command_dispatcher,
        get_command_service,
        get_stream_bridge,
    )
    from dayboard.composition.commands import build_command_service
    from dayboard.db.session import get_session
    from dayboard.main import app

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    def override_user_context() -> UserContext:
        return user_context

    dispatcher = TestCommandDispatcher()
    stream_bridge = TestStreamBridge()
    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_user_context] = override_user_context
    app.dependency_overrides[get_command_service] = lambda: build_command_service(db_session)
    app.dependency_overrides[get_command_dispatcher] = lambda: dispatcher
    app.dependency_overrides[get_stream_bridge] = lambda: stream_bridge
    app.state.test_command_dispatcher = dispatcher
    app.state.test_stream_bridge = stream_bridge
    try:
        yield app
    finally:
        app.dependency_overrides.clear()
