"""Composition root for Dayboard scheduling services."""

from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.scheduling import SchedulingService
from dayboard.db.reminder_repositories import ReminderDeliveryRepository
from dayboard.db.scheduling_repositories import CalendarEntryRepository, TaskItemRepository


def build_scheduling_service(session: AsyncSession) -> SchedulingService:
    return SchedulingService(
        calendar_entries=CalendarEntryRepository(session),
        task_items=TaskItemRepository(session),
        reminders=ReminderDeliveryRepository(session),
    )
