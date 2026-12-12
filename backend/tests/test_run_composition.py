from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from north.runtime import MemoryStreamBridge

from app.core.config import Settings
from app.dependencies.conversation_and_runs import persist_runtime_event
from app.dependencies.runs import build_run_execution_scope
from app.domain.identity import UserContext


async def test_runtime_events_open_a_fresh_transaction_each_time(monkeypatch) -> None:
    sessions: list[object] = []

    @asynccontextmanager
    async def begin():
        session = SimpleNamespace()
        sessions.append(session)
        yield session

    monkeypatch.setattr("app.dependencies.conversation_and_runs.SessionLocal.begin", begin)
    record = AsyncMock()
    build = Mock(return_value=SimpleNamespace(record_runtime_event=record))
    monkeypatch.setattr("app.dependencies.conversation_and_runs.build_run_service", build)
    context, run, event = object(), object(), object()
    await persist_runtime_event(context, run, event)
    await persist_runtime_event(context, run, event)
    assert record.await_count == 2
    record.assert_awaited_with(context, run, event)
    assert [call.args[0] for call in build.call_args_list] == sessions

    assert len(sessions) == 2
    assert sessions[0] is not sessions[1]


def test_run_execution_scope_creates_one_driver_per_run(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_build_agent(*args, **kwargs):
        del args
        captured.update(kwargs)
        return object()

    def fake_build_tools(service, **kwargs):
        captured["tool_lock"] = service.lock
        return []

    monkeypatch.setattr("app.dependencies.runs.build_scheduling_tools", fake_build_tools)
    monkeypatch.setattr("app.dependencies.runs.build_dayboard_agent", fake_build_agent)
    settings = Settings(
        APP_MODEL_NAME="openai:gpt-test",
        DAYBOARD_PROVIDER_BUDGET_STORAGE_URL="memory://",
    )
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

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
    assert captured["tool_lock"] is first.driver.session_lock
    assert first.driver.coordinator is first.coordinator
