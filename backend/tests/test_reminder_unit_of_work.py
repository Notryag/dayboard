from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal
from app.dependencies.reminders import build_reminder_service
from app.dependencies.scheduling import build_calendar_service
from app.domain.calendar import (
    CalendarEntry,
    CalendarEntryCreate,
    CalendarTimingKind,
    Reminder,
)
from app.domain.identity import UserContext
from app.domain.reminders import ReminderDeliveryStatus, ReminderSourceType
from app.models.calendar import CalendarEntryRow
from app.models.reminders import ReminderDeliveryRow
from app.repositories.calendar_repository import CalendarEntryRepository
from app.repositories.reminder_repository import (
    ReminderDeliveryRepository,
    ReminderSourceRepository,
)
from app.services.reminder_service import ReminderService


class ReminderSourceProjectionFailed(RuntimeError):
    pass


class FailingReminderSourceStore:
    async def list_for_deliveries(self, deliveries):
        del deliveries
        return []

    async def lock_for_deliveries(self, deliveries):
        del deliveries
        raise ReminderSourceProjectionFailed("reminder source projection failed")


class SignalingReminderSourceRepository(ReminderSourceRepository):
    def __init__(self, session: AsyncSession, lock_started: asyncio.Event) -> None:
        super().__init__(session)
        self.lock_started = lock_started

    async def lock_for_deliveries(self, deliveries):
        self.lock_started.set()
        return await super().lock_for_deliveries(deliveries)


async def _create_due_reminder(
    db_session: AsyncSession,
    user_context: UserContext,
) -> CalendarEntry:
    calendar_service = build_calendar_service(db_session)
    start = datetime.now(UTC) + timedelta(minutes=5)
    entry = await calendar_service.create_calendar_entry(
        user_context,
        CalendarEntryCreate(
            title="事务边界提醒",
            start_time=start,
            timezone=user_context.timezone,
            reminder=Reminder(offset="PT10M"),
        ),
    )
    await db_session.commit()
    return entry


async def test_reminder_service_leaves_commit_to_outer_transaction(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    await _create_due_reminder(db_session, user_context)
    result = await build_reminder_service(db_session).process_due_in_app()

    assert len(result.delivered_ids) == 1
    delivery_id = result.delivered_ids[0]
    async with SessionLocal() as reader:
        row = await reader.get(ReminderDeliveryRow, delivery_id)
        assert row is not None
        assert row.status == ReminderDeliveryStatus.pending.value
    await db_session.rollback()


async def test_source_lock_failure_leaves_due_delivery_pending(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    await _create_due_reminder(db_session, user_context)
    with pytest.raises(ReminderSourceProjectionFailed):
        async with SessionLocal.begin() as session:
            service = ReminderService(
                ReminderDeliveryRepository(session),
                FailingReminderSourceStore(),
            )
            await service.process_due_in_app()

    row = await db_session.scalar(select(ReminderDeliveryRow))
    assert row is not None
    assert row.status == ReminderDeliveryStatus.pending.value
    assert row.attempt_count == 0


async def test_concurrent_reschedule_finishes_before_worker_claims_old_reminder(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    entry = await _create_due_reminder(db_session, user_context)
    moved_start = entry.start_time + timedelta(days=1)

    async with SessionLocal() as schedule_session:
        moved = await CalendarEntryRepository(schedule_session).reschedule(
            user_context,
            entry_id=entry.id,
            timing_kind=CalendarTimingKind.timed,
            scheduled_date=None,
            start_time=moved_start,
            end_time=None,
            expected_row_version=entry.row_version,
            updated_by_run_id=uuid4(),
            operation_key="concurrent-reschedule",
        )
        assert moved is not None

        lock_started = asyncio.Event()
        async def process_due():
            async with SessionLocal.begin() as worker_session:
                service = ReminderService(
                    ReminderDeliveryRepository(worker_session),
                    SignalingReminderSourceRepository(worker_session, lock_started),
                )
                return await service.process_due_in_app()

        worker_task = asyncio.create_task(process_due())
        await asyncio.wait_for(lock_started.wait(), timeout=1)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(worker_task), timeout=0.05)

        await ReminderDeliveryRepository(schedule_session).replace_pending(
            user_context,
            source_type=ReminderSourceType.calendar_entry,
            source_id=entry.id,
            scheduled_for=moved_start - timedelta(minutes=10),
            payload={
                "title": entry.title,
                "source_type": ReminderSourceType.calendar_entry.value,
                "source_id": str(entry.id),
                "occurs_at": moved_start.isoformat(),
                "timezone": entry.timezone,
            },
        )
        await schedule_session.commit()

        result = await asyncio.wait_for(worker_task, timeout=1)
        assert result.delivered_ids == []

    statuses = set(
        await db_session.scalars(
            select(ReminderDeliveryRow.status).where(
                ReminderDeliveryRow.source_id == entry.id,
            )
        )
    )
    assert statuses == {
        ReminderDeliveryStatus.cancelled.value,
        ReminderDeliveryStatus.pending.value,
    }
    persisted = await db_session.get(CalendarEntryRow, entry.id)
    assert persisted is not None
    assert persisted.start_time == moved_start
