"""Adapter port for product-specific Agent execution."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol

from dayboard.domain.execution import RunExecutionFailure, RunExecutionOutcome
from dayboard.domain.identity import UserContext
from dayboard.domain.runs import AgentRun


RunCompletionCallback = Callable[[RunExecutionOutcome], Awaitable[None]]
RunFailureCallback = Callable[[RunExecutionFailure], Awaitable[bool]]


class RunExecutionDriver(Protocol):
    async def execute(
        self,
        context: UserContext,
        run: AgentRun,
        input_message: str,
        *,
        on_completed: RunCompletionCallback,
        on_failed: RunFailureCallback,
    ) -> None: ...

    def failure_from_exception(self, exc: Exception) -> RunExecutionFailure: ...
