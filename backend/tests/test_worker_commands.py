from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.domain.runs import AgentRunStatus
from app.services.run_execution_coordinator import RunExecutionCoordinator
from app.workers.commands import WorkerSettings, execute_command_run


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

    run = SimpleNamespace(id=run_id, user_id=user_id, status=AgentRunStatus.running)
    lookup = AsyncMock(return_value=run)
    coordinator = RunExecutionCoordinator(
        unit_of_work=SimpleNamespace(
            runs=SimpleNamespace(get_for_worker=lookup),
            events=SimpleNamespace(
                get_execution_input_for_run=AsyncMock(
                    return_value=SimpleNamespace(event_type="agent.input", content="hello")
                )
            ),
            threads=SimpleNamespace(),
            states=SimpleNamespace(),
            rollback=AsyncMock(),
        ),
    )
    coordinator.fail = AsyncMock(return_value=True)

    async def execute(context, loaded_run, message, *, on_completed, on_failed):
        assert context.user_id == user_id
        assert loaded_run is run
        assert message == "hello"
        await on_failed(failure)

    failure = object()
    driver = SimpleNamespace(execute=AsyncMock(side_effect=execute))
    scope = SimpleNamespace(coordinator=coordinator, driver=driver)

    monkeypatch.setattr(
        "app.workers.commands.SessionLocal",
        lambda: FakeSessionContext(),
    )
    monkeypatch.setattr(
        "app.workers.commands.build_run_execution_scope",
        lambda session, **kwargs: (
            captured.update(session=session, **kwargs) or scope
        ),
    )

    await execute_command_run(
        {"checkpointer": "checkpoint", "redis": object()},
        str(run_id),
    )

    lookup.assert_awaited_once_with(run_id)
    driver.execute.assert_awaited_once()
    coordinator.fail.assert_awaited_once_with(driver.execute.await_args.args[0], run_id, failure)
    assert captured["session"] is not None
    assert captured["checkpointer"] == "checkpoint"
