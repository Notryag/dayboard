from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from dayboard.workers.commands import WorkerSettings, execute_command_run


def test_command_run_job_does_not_retry_a_terminal_failed_run() -> None:
    [job] = WorkerSettings.functions

    assert job.max_tries == 1


async def test_worker_restores_execution_context_from_persisted_run(monkeypatch) -> None:
    user_id = uuid4()
    run_id = uuid4()
    captured = {}

    class FakeSessionContext:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    class FakeRunService:
        async def get_run_for_worker(self, requested_run_id):
            assert requested_run_id == run_id
            return SimpleNamespace(
                user_id=user_id,
            )

    coordinator = SimpleNamespace(runs=FakeRunService(), execute=AsyncMock())
    scope = SimpleNamespace(coordinator=coordinator, driver=object())

    monkeypatch.setattr(
        "dayboard.workers.commands.SessionLocal",
        lambda: FakeSessionContext(),
    )
    monkeypatch.setattr(
        "dayboard.workers.commands.build_run_execution_scope",
        lambda session, **kwargs: (
            captured.update(session=session, **kwargs) or scope
        ),
    )

    await execute_command_run(
        {"checkpointer": "checkpoint", "redis": object()},
        str(run_id),
    )

    coordinator.execute.assert_awaited_once()
    context, executed_run_id, driver = coordinator.execute.await_args.args
    assert context.user_id == user_id
    assert executed_run_id == run_id
    assert driver is scope.driver
    assert captured["session"] is not None
    assert captured["checkpointer"] == "checkpoint"
