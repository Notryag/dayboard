from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

from north.runtime import MemoryStreamBridge

from dayboard.composition.conversation_and_runs import open_runtime_event_service
from dayboard.composition.runs import build_run_execution_scope
from dayboard.config import Settings
from dayboard.domain.identity import UserContext


async def test_runtime_events_open_a_fresh_transaction_each_time(monkeypatch) -> None:
    sessions: list[object] = []

    @asynccontextmanager
    async def begin():
        session = SimpleNamespace()
        sessions.append(session)
        yield session

    monkeypatch.setattr("dayboard.composition.conversation_and_runs.SessionLocal.begin", begin)
    async with open_runtime_event_service() as first:
        async with open_runtime_event_service() as second:
            assert first is not second

    assert len(sessions) == 2
    assert sessions[0] is not sessions[1]


def test_run_execution_scope_creates_one_driver_per_run(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_build_agent(*args, **kwargs):
        del args
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("dayboard.composition.runs.build_dayboard_agent", fake_build_agent)
    settings = Settings(
        APP_MODEL_NAME="openai:gpt-test",
        DAYBOARD_PROVIDER_BUDGET_STORAGE_URL="memory://",
    )
    session = SimpleNamespace()

    first = build_run_execution_scope(
        session,
        settings=settings,
        stream_bridge=MemoryStreamBridge(),
    )
    second = build_run_execution_scope(
        session,
        settings=settings,
        stream_bridge=MemoryStreamBridge(),
    )

    assert first is not second
    assert first.driver is not second.driver
    first.driver.agent_factory(
        UserContext(
            user_id=uuid4(),
            timezone="Asia/Shanghai",
            locale="zh-CN",
        ),
        uuid4(),
        [],
    )
    assert captured["session_lock"] is first.driver.session_lock
