"""Composition root for Dayboard scheduling services."""

from app.dependencies.session import SessionDep
from app.repositories.reminder_repository import ReminderDeliveryRepository
from app.repositories.scheduling_repository import CalendarEntryRepository, TaskItemRepository
from app.services.scheduling_service import SchedulingService


def build_scheduling_service(session: SessionDep) -> SchedulingService:
    return SchedulingService(
        calendar_entries=CalendarEntryRepository(session),
        task_items=TaskItemRepository(session),
        reminders=ReminderDeliveryRepository(session),
    )
