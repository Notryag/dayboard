"""Composition root for Dayboard scheduling services."""

from typing import Annotated

from fastapi import Depends

from app.dependencies.session import SessionDep
from app.repositories.calendar_repository import CalendarEntryRepository
from app.repositories.reminder_repository import ReminderDeliveryRepository
from app.repositories.task_repository import TaskItemRepository
from app.services.calendar_service import CalendarService
from app.services.task_service import TaskService


def build_calendar_service(session: SessionDep) -> CalendarService:
    return CalendarService(
        calendar_entries=CalendarEntryRepository(session),
        reminders=ReminderDeliveryRepository(session),
    )


def build_task_service(session: SessionDep) -> TaskService:
    return TaskService(
        task_items=TaskItemRepository(session),
        reminders=ReminderDeliveryRepository(session),
    )


CalendarDep = Annotated[CalendarService, Depends(build_calendar_service)]
TaskDep = Annotated[TaskService, Depends(build_task_service)]
