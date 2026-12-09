from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

from dayboard.domain.events import EventExtensionEnvelope
from dayboard.domain.identity import UserContext
from dayboard.app.run_service import AgentRunService
from dayboard.domain.runs import AgentRun, AgentRunEvent, AgentRunEventCategory, AgentRunStatus


class MemoryRunStore:
    def __init__(self) -> None:
        self.records: dict[UUID, AgentRun] = {}

    async def create(
        self,
        context: UserContext,
        *,
        thread_id: UUID,
        status: AgentRunStatus,
        run_id: UUID | None,
        model_name: str | None = None,
        first_human_message: str | None = None,
    ) -> AgentRun:
        now = datetime.now(UTC)
        run = AgentRun(
            id=run_id or uuid4(),
            user_id=context.user_id,
            thread_id=thread_id,
            status=status,
            model_name=model_name,
            message_count=1 if first_human_message else 0,
            first_human_message=first_human_message,
            created_at=now,
            updated_at=now,
        )
        self.records[run.id] = run
        return run

    async def transition_status(
        self,
        context: UserContext,
        run_id: UUID,
        *,
        from_statuses: set[AgentRunStatus],
        status: AgentRunStatus,
        error: str | None = None,
        message_count: int | None = None,
        first_human_message: str | None = None,
        last_ai_message: str | None = None,
    ) -> AgentRun | None:
        run = self.records.get(run_id)
        if (
            run is None
            or run.user_id != context.user_id
            or run.status not in from_statuses
        ):
            return None
        updated = run.model_copy(
            update={
                "status": status,
                "error": error or run.error,
                "message_count": message_count if message_count is not None else run.message_count,
                "first_human_message": first_human_message or run.first_human_message,
                "last_ai_message": last_ai_message or run.last_ai_message,
                "updated_at": datetime.now(UTC),
            }
        )
        self.records[run_id] = updated
        return updated

    async def get(self, context: UserContext, run_id: UUID) -> AgentRun | None:
        run = self.records.get(run_id)
        if run is None or run.user_id != context.user_id:
            return None
        return run

    async def get_for_update(
        self,
        context: UserContext,
        run_id: UUID,
    ) -> AgentRun | None:
        return await self.get(context, run_id)

    async def get_for_worker(self, run_id: UUID) -> AgentRun | None:
        return self.records.get(run_id)

    async def get_active_for_thread(
        self,
        context: UserContext,
        thread_id: UUID,
    ) -> AgentRun | None:
        return next(
            (
                run
                for run in self.records.values()
                if run.user_id == context.user_id
                and run.thread_id == thread_id
                and run.status in {AgentRunStatus.queued, AgentRunStatus.running}
            ),
            None,
        )

    async def list_stale_running(self, *, updated_before: datetime) -> list[AgentRun]:
        return [
            run
            for run in self.records.values()
            if run.status == AgentRunStatus.running and run.updated_at < updated_before
        ]

    async def list_stale_queued(self, *, created_before: datetime) -> list[AgentRun]:
        return [
            run
            for run in self.records.values()
            if run.status == AgentRunStatus.queued and run.created_at < created_before
        ]


class MemoryRunEventStore:
    def __init__(self) -> None:
        self.events: list[AgentRunEvent] = []

    async def append(
        self,
        context: UserContext,
        *,
        thread_id: UUID,
        run_id: UUID,
        event_type: str,
        category: AgentRunEventCategory,
        content: str | None = None,
        extension: EventExtensionEnvelope | None = None,
    ) -> AgentRunEvent:
        event = AgentRunEvent(
            id=uuid4(),
            thread_id=thread_id,
            run_id=run_id,
            seq=len(self.events) + 1,
            event_type=event_type,
            category=category,
            content=content,
            extension=extension,
            created_at=datetime.now(UTC),
        )
        self.events.append(event)
        return event

    async def list_for_run(
        self,
        context: UserContext,
        run_id: UUID,
        *,
        after_seq: int = 0,
    ) -> list[AgentRunEvent]:
        return [
            event
            for event in self.events
            if event.run_id == run_id
            and event.seq > after_seq
        ]


class MemoryRunUnitOfWork:
    def __init__(self) -> None:
        self.runs = MemoryRunStore()
        self.events = MemoryRunEventStore()
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


def test_run_lifecycle_is_storage_independent() -> None:
    async def scenario() -> None:
        context = UserContext(
            user_id=uuid4(),
            timezone="Asia/Shanghai",
            locale="zh-CN",
        )
        unit_of_work = MemoryRunUnitOfWork()
        service = AgentRunService(unit_of_work)

        run = await service.create_run(
            context,
            thread_id=uuid4(),
            first_human_message="记录今天的饮食",
        )
        assert await service.mark_running(context, run)
        assert await service.mark_completed(context, run, result_message="已记录")

        completed = await service.get_run(context, run.id)
        assert completed is not None
        assert completed.status == AgentRunStatus.completed
        assert completed.last_ai_message == "已记录"
        assert [event.event_type for event in await service.list_events(context, run.id)] == [
            "run.created",
            "run.started",
            "run.completed",
        ]

    asyncio.run(scenario())


def test_failed_run_records_platform_owned_extension() -> None:
    async def scenario() -> None:
        context = UserContext(
            user_id=uuid4(),
            timezone="Asia/Shanghai",
            locale="zh-CN",
        )
        unit_of_work = MemoryRunUnitOfWork()
        service = AgentRunService(unit_of_work)
        run = await service.create_run(
            context,
            thread_id=uuid4(),
            first_human_message="记录今天的饮食",
        )

        assert await service.mark_failed(
            context,
            run,
            error_type="ProviderUnavailable",
            error_message="服务暂时不可用",
        )

        event = (await service.list_events(context, run.id))[-1]
        assert event.extension is not None
        assert event.extension.kind == "agent-platform.failure"
        assert event.extension.schema_version == 1
        assert event.extension.payload == {"error_type": "ProviderUnavailable"}

    asyncio.run(scenario())
