from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionLocal
from app.dependencies.scheduling import build_calendar_service
from app.domain.calendar import CalendarEntryCreate, Reminder
from app.domain.identity import UserContext
from app.models.calendar import CalendarEntryRow
from app.repositories.calendar_repository import CalendarEntryRepository
from app.services.calendar_service import CalendarService


class ReminderWriteFailed(RuntimeError):
    pass


class FailingReminderScheduleStore:
    async def replace_pending(self, *args, **kwargs) -> None:
        del args, kwargs
        raise ReminderWriteFailed("reminder outbox write failed")


async def test_calendar_service_leaves_commit_to_outer_transaction(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_calendar_service(db_session)
    start = datetime.now(UTC) + timedelta(days=1)

    entry = await service.create_calendar_entry(
        user_context,
        CalendarEntryCreate(
            title="外层事务提交",
            start_time=start,
            timezone=user_context.timezone,
            reminder=Reminder(offset="PT10M"),
        ),
    )

    assert entry.title == "外层事务提交"
    async with SessionLocal() as reader:
        assert await reader.get(CalendarEntryRow, entry.id) is None


async def test_reminder_failure_rolls_back_schedule_and_outbox_together(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = CalendarService(
        calendar_entries=CalendarEntryRepository(db_session),
        reminders=FailingReminderScheduleStore(),
    )

    with pytest.raises(ReminderWriteFailed):
        await service.create_calendar_entry(
            user_context,
            CalendarEntryCreate(
                title="原子回滚",
                start_time=datetime.now(UTC) + timedelta(days=1),
                timezone=user_context.timezone,
                reminder=Reminder(offset="PT10M"),
            ),
        )

    await db_session.rollback()
    persisted = await db_session.scalar(
        select(CalendarEntryRow).where(CalendarEntryRow.title == "原子回滚")
    )
    assert persisted is None
