"""Compose the Run coordinator and North driver for a worker job."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from north import CompactionHook, RunExecutor
from north.runtime import StreamBridge
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.clarification_candidates import RunClarificationCandidates
from app.agent.factory import build_dayboard_agent
from app.agent.run_execution import (
    DayboardRunExecutionDriver,
    RunExecutorFactory,
)
from app.agent.tools import build_scheduling_tools
from app.contracts.provider_usage_ports import ProviderUsageSettlementPort
from app.core.config import Settings, get_settings
from app.db.provider_usage_settlement import SqlAlchemyProviderUsageSettlement
from app.db.session import SessionLocal
from app.dependencies.conversation_and_runs import build_run_coordinator, persist_runtime_event
from app.dependencies.scheduling import build_scheduling_tool_service
from app.domain.identity import UserContext
from app.services.provider_budget_service import ProviderBudgetService
from app.services.run_execution_coordinator import RunExecutionCoordinator


@dataclass(frozen=True, slots=True)
class RunExecutionScope:
    coordinator: RunExecutionCoordinator
    driver: DayboardRunExecutionDriver


def build_run_execution_scope(
    session: AsyncSession,
    *,
    stream_bridge: StreamBridge,
    settings: Settings | None = None,
    budget_guard: ProviderBudgetService | None = None,
    provider_usage: ProviderUsageSettlementPort | None = None,
    checkpointer: object | None = None,
    executor_factory: RunExecutorFactory = RunExecutor,
) -> RunExecutionScope:
    resolved_settings = settings or get_settings()
    session_lock = asyncio.Lock()
    coordinator = build_run_coordinator(session)
    clarification_candidates = RunClarificationCandidates()

    def create_agent(
        context: UserContext,
        run_id: UUID,
        compaction_hooks: Sequence[CompactionHook],
    ) -> object:
        service = build_scheduling_tool_service(
            session,
            context,
            run_id,
            session_lock=session_lock,
            run_unit_of_work=coordinator.unit_of_work,
        )
        return build_dayboard_agent(
            resolved_settings,
            tools=build_scheduling_tools(
                service, clarification_candidates=clarification_candidates
            ),
            context=context,
            run_id=run_id,
            checkpointer=checkpointer,
            compaction_hooks=list(compaction_hooks),
            clarification_candidates=clarification_candidates,
        )

    driver = DayboardRunExecutionDriver(
        agent_factory=create_agent,
        coordinator=coordinator,
        budget_guard=budget_guard or ProviderBudgetService(resolved_settings),
        provider_usage=provider_usage or SqlAlchemyProviderUsageSettlement(SessionLocal),
        persist_runtime_event=persist_runtime_event,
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
