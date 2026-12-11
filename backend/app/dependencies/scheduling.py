"""Composition root for Dayboard scheduling services."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.reminder_repositories import ReminderDeliveryRepository
from app.repositories.scheduling_repositories import CalendarEntryRepository, TaskItemRepository
from app.services.scheduling import SchedulingService


def build_scheduling_service(session: AsyncSession) -> SchedulingService:
    return SchedulingService(
        calendar_entries=CalendarEntryRepository(session),
        task_items=TaskItemRepository(session),
        reminders=ReminderDeliveryRepository(session),
    )
