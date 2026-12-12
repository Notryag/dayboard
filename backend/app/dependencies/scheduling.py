"""Composition root for Dayboard scheduling services."""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.run_unit_of_work import RunUnitOfWork
from app.dependencies.session import SessionDep
from app.domain.identity import UserContext
from app.repositories.calendar_repository import CalendarEntryRepository
from app.repositories.reminder_repository import ReminderDeliveryRepository
from app.repositories.task_repository import TaskItemRepository
from app.services.calendar_service import CalendarService
from app.services.scheduling_tool_service import SchedulingToolService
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


def build_scheduling_tool_service(
    session: AsyncSession,
    context: UserContext,
    run_id: UUID | None,
    *,
    session_lock: asyncio.Lock | None = None,
    run_unit_of_work: RunUnitOfWork | None = None,
) -> SchedulingToolService:
    return SchedulingToolService(
        context=context,
        run_id=run_id,
        calendar=build_calendar_service(session),
        tasks=build_task_service(session),
        lock=session_lock or asyncio.Lock(),
        commit=session.commit,
        rollback=session.rollback,
        run_unit_of_work=run_unit_of_work,
    )


CalendarDep = Annotated[CalendarService, Depends(build_calendar_service)]
TaskDep = Annotated[TaskService, Depends(build_task_service)]
