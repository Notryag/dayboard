"""Persisted Run lifecycle operations."""

from __future__ import annotations

import asyncio
from datetime import datetime
from uuid import UUID

from app.contracts.conversation_presentations import build_dayboard_presentation
from app.contracts.run_event_extensions import ProjectedRuntimeEvent
from app.domain.errors import RunNotFoundError
from app.domain.events import (
    EventExtensionEnvelope,
    build_run_failure_event_extension,
)
from app.domain.execution import RunExecutionFailure
from app.domain.identity import UserContext
from app.domain.runs import AgentRun, AgentRunEvent, AgentRunEventCategory, AgentRunStatus
from app.repositories.run_repository import AgentRunEventRepository, AgentRunRepository
from app.services.conversation_service import ConversationService
from app.services.provider_budget_service import ProviderBudgetExceeded
from app.services.run_receipts import load_run_receipts, update_receipt_message


def project_run_failure(
    exc: Exception,
    *,
    presentation_parts: list[dict] | None = None,
) -> RunExecutionFailure:
    return RunExecutionFailure(
        error_type=type(exc).__name__,
        error_message=safe_error_message(exc),
        presentation=build_dayboard_presentation(presentation_parts or []),
    )


def safe_error_message(exc: Exception) -> str:
    if isinstance(exc, ProviderBudgetExceeded):
        if exc.budget_type in {"run_requests", "run_tokens"}:
            return "本次操作已达到 AI 执行上限，请查看已完成的安排，并将剩余操作分开提交。"
        if exc.budget_type == "request":
            return "请求有点频繁，请稍等一分钟后再试。"
        return "今天的 AI 使用额度已用完，请明天再试。"
    if getattr(exc, "status_code", None) == 429:
        return "AI 服务当前有点繁忙，请稍等几分钟后再试。"
    message = str(exc).strip() or type(exc).__name__
    return message[:4000]


class AgentRunService:
    def __init__(self, runs: AgentRunRepository, events: AgentRunEventRepository) -> None:
        self.runs = runs
        self.events = events

    async def create_run(
        self,
        context: UserContext,
        *,
        first_human_message: str,
        thread_id: UUID,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
        model_name: str | None = None,
    ) -> AgentRun:
        run = await self.runs.create(
            context,
            thread_id=thread_id,
            status=AgentRunStatus.queued,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            model_name=model_name,
            first_human_message=first_human_message[:2000],
        )
        await self.events.append(
            context,
            thread_id=run.thread_id,
            run_id=run.id,
            event_type="run.created",
            category=AgentRunEventCategory.lifecycle,
        )
        return run

    async def mark_running(self, context: UserContext, run: AgentRun) -> bool:
        transitioned = await self.runs.transition_status(
            context,
            run.id,
            from_statuses={AgentRunStatus.queued},
            status=AgentRunStatus.running,
        )
        if not transitioned:
            return False
        await self.events.append(
            context,
            thread_id=run.thread_id,
            run_id=run.id,
            event_type="run.started",
            category=AgentRunEventCategory.lifecycle,
        )
        return True

    async def record_runtime_event(
        self, context: UserContext, run: AgentRun, event: ProjectedRuntimeEvent
    ) -> None:
        latest = await self.runs.get(context, run.id)
        if latest is None or latest.status != AgentRunStatus.running:
            raise asyncio.CancelledError()
        await self.append_progress(
            context,
            run.thread_id,
            run.id,
            event_type=event.event_type,
            content=event.content,
            extension=event.extension,
            category=event.category,
        )

    async def append_progress(
        self,
        context: UserContext,
        thread_id: UUID,
        run_id: UUID,
        *,
        event_type: str,
        content: str,
        extension: EventExtensionEnvelope | None = None,
        category: AgentRunEventCategory = AgentRunEventCategory.tool,
    ) -> None:
        await self.events.append(
            context,
            thread_id=thread_id,
            run_id=run_id,
            event_type=event_type,
            category=category,
            content=content,
            extension=extension,
        )

    async def mark_completed(
        self,
        context: UserContext,
        run: AgentRun,
        *,
        result_message: str,
        extension: EventExtensionEnvelope | None = None,
    ) -> bool:
        transitioned = await self.runs.transition_status(
            context,
            run.id,
            from_statuses={AgentRunStatus.running},
            status=AgentRunStatus.completed,
            message_count=run.message_count + 1,
            last_ai_message=result_message[:2000],
        )
        if not transitioned:
            return False
        await self.events.append(
            context,
            thread_id=run.thread_id,
            run_id=run.id,
            event_type="run.completed",
            category=AgentRunEventCategory.lifecycle,
            extension=extension,
        )
        return True

    async def mark_needs_clarification(
        self,
        context: UserContext,
        run: AgentRun,
        *,
        question: str,
        extension: EventExtensionEnvelope | None = None,
    ) -> bool:
        transitioned = await self.runs.transition_status(
            context,
            run.id,
            from_statuses={AgentRunStatus.running},
            status=AgentRunStatus.needs_clarification,
            message_count=run.message_count + 1,
            last_ai_message=question[:2000],
        )
        if not transitioned:
            return False
        await self.events.append(
            context,
            thread_id=run.thread_id,
            run_id=run.id,
            event_type="run.needs_clarification",
            category=AgentRunEventCategory.clarification,
            content=question,
            extension=extension,
        )
        return True

    async def mark_failed(
        self,
        context: UserContext,
        run: AgentRun,
        *,
        error_type: str,
        error_message: str,
        from_statuses: set[AgentRunStatus] | None = None,
    ) -> bool:
        transitioned = await self.runs.transition_status(
            context,
            run.id,
            from_statuses=from_statuses or {AgentRunStatus.queued, AgentRunStatus.running},
            status=AgentRunStatus.failed,
            error=f"{error_type}: {error_message}"[:4000],
            message_count=run.message_count + 1,
            last_ai_message=error_message[:2000],
        )
        if not transitioned:
            return False
        await self.events.append(
            context,
            thread_id=run.thread_id,
            run_id=run.id,
            event_type="run.failed",
            category=AgentRunEventCategory.error,
            content=error_message,
            extension=build_run_failure_event_extension(error_type),
        )
        return True

    async def mark_cancelled(
        self,
        context: UserContext,
        run: AgentRun,
        *,
        event_content: str | None = None,
    ) -> bool:
        transitioned = await self.runs.transition_status(
            context,
            run.id,
            from_statuses={AgentRunStatus.queued, AgentRunStatus.running},
            status=AgentRunStatus.cancelled,
            message_count=run.message_count + (1 if event_content else 0),
            last_ai_message=event_content[:2000] if event_content else None,
        )
        if not transitioned:
            return False
        await self.events.append(
            context,
            thread_id=run.thread_id,
            run_id=run.id,
            event_type="run.cancelled",
            category=AgentRunEventCategory.lifecycle,
            content=event_content,
        )
        return True

    async def get_run(self, context: UserContext, run_id: UUID) -> AgentRun | None:
        return await self.runs.get(context, run_id)

    async def require_run(self, context: UserContext, run_id: UUID) -> AgentRun:
        run = await self.get_run(context, run_id)
        if run is None:
            raise RunNotFoundError("Run not found")
        return run

    async def get_run_for_update(
        self,
        context: UserContext,
        run_id: UUID,
    ) -> AgentRun | None:
        return await self.runs.get_for_update(context, run_id)

    async def get_active_thread_run(
        self,
        context: UserContext,
        thread_id: UUID,
    ) -> AgentRun | None:
        return await self.runs.get_active_for_thread(context, thread_id)

    async def list_events(
        self,
        context: UserContext,
        run_id: UUID,
        *,
        after_seq: int = 0,
    ) -> list[AgentRunEvent]:
        return await self.events.list_for_run(context, run_id, after_seq=after_seq)

    async def recover_stale_running(
        self,
        *,
        updated_before: datetime,
        timezone: str,
        locale: str,
        conversations: ConversationService,
    ) -> list[UUID]:
        recovered: list[UUID] = []
        for run in await self.runs.lock_stale_running(updated_before=updated_before):
            context = UserContext(user_id=run.user_id, timezone=timezone, locale=locale)
            receipts = await load_run_receipts(self.events, context, run.id)
            message = (
                "执行已中断，部分操作已完成，请查看结果，仅继续未完成的操作，避免重复提交。"
                if receipts
                else "执行超时，请重试"
            )
            if await self.mark_failed(
                context,
                run,
                error_type="StaleRunRecovered",
                error_message=message,
                from_statuses={AgentRunStatus.running},
            ):
                await update_receipt_message(conversations, context, run, receipts, content=message)
                recovered.append(run.id)
        return recovered

    async def recover_stale_queued(
        self,
        *,
        created_before: datetime,
        timezone: str,
        locale: str,
    ) -> list[UUID]:
        recovered: list[UUID] = []
        for run in await self.runs.list_stale_queued(created_before=created_before):
            context = UserContext(user_id=run.user_id, timezone=timezone, locale=locale)
            if await self.mark_failed(
                context,
                run,
                error_type="QueueWaitTimeout",
                error_message="排队超时，请重试",
                from_statuses={AgentRunStatus.queued},
            ):
                recovered.append(run.id)
        return recovered
