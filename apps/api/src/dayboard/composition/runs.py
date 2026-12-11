"""Compose the Run coordinator and North driver for a worker job."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from north import CompactionHook, RunExecutor
from north.runtime import StreamBridge
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.domain.identity import UserContext
from dayboard.app.run_unit_of_work import RunUnitOfWork
from dayboard.agent.budget import ProviderBudgetGuard
from dayboard.agent.factory import build_dayboard_agent
from dayboard.agent.clarification_candidates import RunClarificationCandidates
from dayboard.agent.run_execution import (
    DayboardAgentFactory,
    DayboardRunExecutionDriver,
    RunExecutorFactory,
)
from dayboard.app.provider_usage_ports import ProviderUsageSettlementPort
from dayboard.app.run_execution_coordinator import RunExecutionCoordinator
from dayboard.composition.conversation_and_runs import open_runtime_event_service
from dayboard.config import Settings, get_settings
from dayboard.db.run_unit_of_work import SqlAlchemyRunUnitOfWork
from dayboard.db.provider_usage_settlement import SqlAlchemyProviderUsageSettlement
from dayboard.db.session import SessionLocal


@dataclass(frozen=True, slots=True)
class RunExecutionScope:
    coordinator: RunExecutionCoordinator
    driver: DayboardRunExecutionDriver


def build_dayboard_agent_factory(
    settings: Settings,
    session: AsyncSession,
    *,
    checkpointer: object | None = None,
    session_lock: asyncio.Lock | None = None,
    clarification_candidates: RunClarificationCandidates | None = None,
    run_unit_of_work: RunUnitOfWork | None = None,
) -> DayboardAgentFactory:
    def create_agent(
        context: UserContext,
        run_id: UUID,
        compaction_hooks: Sequence[CompactionHook],
    ) -> object:
        return build_dayboard_agent(
            settings,
            session=session,
            context=context,
            run_id=run_id,
            session_lock=session_lock,
            checkpointer=checkpointer,
            compaction_hooks=list(compaction_hooks),
            clarification_candidates=clarification_candidates,
            run_unit_of_work=run_unit_of_work,
        )

    return create_agent


def build_run_execution_scope(
    session: AsyncSession,
    *,
    stream_bridge: StreamBridge,
    settings: Settings | None = None,
    budget_guard: ProviderBudgetGuard | None = None,
    provider_usage: ProviderUsageSettlementPort | None = None,
    checkpointer: object | None = None,
    executor_factory: RunExecutorFactory = RunExecutor,
) -> RunExecutionScope:
    resolved_settings = settings or get_settings()
    session_lock = asyncio.Lock()
    unit_of_work = SqlAlchemyRunUnitOfWork(session)
    coordinator = RunExecutionCoordinator(unit_of_work)
    clarification_candidates = RunClarificationCandidates()
    driver = DayboardRunExecutionDriver(
        unit_of_work=unit_of_work,
        conversations=coordinator.conversations,
        runs=coordinator.runs,
        budget_guard=budget_guard or ProviderBudgetGuard(resolved_settings),
        provider_usage=provider_usage or SqlAlchemyProviderUsageSettlement(SessionLocal),
        open_event_service=open_runtime_event_service,
        agent_factory=build_dayboard_agent_factory(
            resolved_settings,
            session,
            checkpointer=checkpointer,
            session_lock=session_lock,
            clarification_candidates=clarification_candidates,
            run_unit_of_work=unit_of_work,
        ),
        model_name=resolved_settings.agent_model_name,
        stream_bridge=stream_bridge,
        executor_factory=executor_factory,
        session_lock=session_lock,
        clarification_candidates=clarification_candidates,
    )
    return RunExecutionScope(
        coordinator=coordinator,
        driver=driver,
    )
