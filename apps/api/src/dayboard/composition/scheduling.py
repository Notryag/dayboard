"""Composition root for Dayboard scheduling services."""

from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.schedule_queries import ScheduleQueryService
from dayboard.app.scheduling import SchedulingService
from dayboard.db.reminder_repositories import ReminderDeliveryRepository
from dayboard.db.repositories import CalendarEntryRepository, TaskItemRepository


def build_scheduling_service(session: AsyncSession) -> SchedulingService:
    return SchedulingService(
        calendar_entries=CalendarEntryRepository(session),
        task_items=TaskItemRepository(session),
        reminders=ReminderDeliveryRepository(session),
    )


def build_schedule_query_service(session: AsyncSession) -> ScheduleQueryService:
    return ScheduleQueryService(
        calendar_entries=CalendarEntryRepository(session),
        task_items=TaskItemRepository(session),
    )
