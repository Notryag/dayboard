from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from dayboard.domain.identity import UserContext
from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from dayboard.api.auth import get_user_context
from dayboard.app.schedule_queries import (
    CalendarEntryView,
    SchedulePage,
    TaskItemView,
)
from dayboard.composition.http import SchedulingDep, SchedulingWriteDep
from dayboard.domain.calendar import CalendarTimingKind
from dayboard.domain.tasks import TaskStatus

router = APIRouter()


class ScheduleMutationRequest(BaseModel):
    expected_row_version: int = Field(ge=1)


class CalendarEntryUpdateRequest(ScheduleMutationRequest):
    title: str = Field(min_length=1, max_length=240)
    timing_kind: Literal["timed", "anytime"]
    scheduled_date: date | None = None
    start_time: AwareDatetime | None = None
    duration_minutes: int | None = Field(default=None, ge=5, le=10080)

    @model_validator(mode="after")
    def validate_timing(self) -> CalendarEntryUpdateRequest:
        if self.timing_kind == "anytime":
            if (
                self.scheduled_date is None
                or self.start_time is not None
                or self.duration_minutes is not None
            ):
                raise ValueError("anytime entries require only scheduled_date")
        elif (
            self.start_time is None
            or self.duration_minutes is None
            or self.scheduled_date is not None
        ):
            raise ValueError("timed entries require start_time and duration_minutes")
        return self


class TaskItemUpdateRequest(ScheduleMutationRequest):
    title: str = Field(min_length=1, max_length=240)
    due_at: AwareDatetime | None


@router.get("/api/calendar-entries", response_model=SchedulePage[CalendarEntryView])
async def list_calendar_entries(
    service: SchedulingDep,
    calendar_status: Literal["current", "scheduled", "completed", "cancelled", "all"] = Query(
        default="current", alias="status"
    ),
    period: Literal["today", "tomorrow"] | None = Query(default=None),
    selected_date: date | None = Query(default=None, alias="date"),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    cursor: str | None = Query(default=None, min_length=1, max_length=1000),
    limit: int = Query(default=50, ge=1, le=100),
    user_context: UserContext = Depends(get_user_context),
) -> SchedulePage[CalendarEntryView]:
    return await service.list_calendar_entries(
        user_context,
        status=calendar_status,
        period=period,
        selected_date=selected_date,
        start_time=from_time,
        end_time=to_time,
        cursor=cursor,
        limit=limit,
    )


@router.get("/api/task-items", response_model=SchedulePage[TaskItemView])
async def list_task_items(
    service: SchedulingDep,
    task_status: str = Query(
        default="open",
        alias="status",
        pattern="^(open|completed|cancelled|all)$",
    ),
    due_kind: Literal["all", "dated", "undated"] = Query(default="all"),
    selected_date: date | None = Query(default=None, alias="date"),
    due_from: datetime | None = Query(default=None),
    due_to: datetime | None = Query(default=None),
    cursor: str | None = Query(default=None, min_length=1, max_length=1000),
    limit: int = Query(default=50, ge=1, le=100),
    user_context: UserContext = Depends(get_user_context),
) -> SchedulePage[TaskItemView]:
    return await service.list_task_items(
        user_context,
        status=None if task_status == "all" else TaskStatus(task_status),
        due_kind=due_kind,
        selected_date=selected_date,
        due_from=due_from,
        due_to=due_to,
        cursor=cursor,
        limit=limit,
    )


@router.post("/api/calendar-entries/{entry_id}/cancel", response_model=CalendarEntryView)
async def cancel_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    service: SchedulingWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    entry = await service.cancel_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    return CalendarEntryView.from_domain(entry)


@router.post("/api/calendar-entries/{entry_id}/complete", response_model=CalendarEntryView)
async def complete_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    service: SchedulingWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    entry = await service.complete_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    return CalendarEntryView.from_domain(entry)


@router.post("/api/calendar-entries/{entry_id}/reopen", response_model=CalendarEntryView)
async def reopen_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    service: SchedulingWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    entry = await service.reopen_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    return CalendarEntryView.from_domain(entry)


@router.put("/api/calendar-entries/{entry_id}", response_model=CalendarEntryView)
async def update_calendar_entry_from_ui(
    entry_id: UUID,
    body: CalendarEntryUpdateRequest,
    service: SchedulingWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    entry = await service.update_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        title=body.title,
        timing_kind=CalendarTimingKind(body.timing_kind),
        scheduled_date=body.scheduled_date,
        start_time=body.start_time,
        end_time=(
            body.start_time + timedelta(minutes=body.duration_minutes)
            if body.start_time is not None and body.duration_minutes is not None
            else None
        ),
        expected_row_version=body.expected_row_version,
    )
    return CalendarEntryView.from_domain(entry)


@router.post("/api/task-items/{task_id}/complete", response_model=TaskItemView)
async def complete_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    service: SchedulingWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    task = await service.set_task_status_from_ui(
        user_context,
        task_id=task_id,
        status=TaskStatus.completed,
        expected_row_version=body.expected_row_version,
    )
    return TaskItemView.from_domain(task)


@router.post("/api/task-items/{task_id}/reopen", response_model=TaskItemView)
async def reopen_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    service: SchedulingWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    task = await service.set_task_status_from_ui(
        user_context,
        task_id=task_id,
        status=TaskStatus.open,
        expected_row_version=body.expected_row_version,
    )
    return TaskItemView.from_domain(task)


@router.put("/api/task-items/{task_id}", response_model=TaskItemView)
async def update_task_item_from_ui(
    task_id: UUID,
    body: TaskItemUpdateRequest,
    service: SchedulingWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    task = await service.update_task_item_from_ui(
        user_context,
        task_id=task_id,
        title=body.title,
        due_at=body.due_at,
        expected_row_version=body.expected_row_version,
    )
    return TaskItemView.from_domain(task)


@router.post("/api/task-items/{task_id}/cancel", response_model=TaskItemView)
async def cancel_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    service: SchedulingWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    task = await service.set_task_status_from_ui(
        user_context,
        task_id=task_id,
        status=TaskStatus.cancelled,
        expected_row_version=body.expected_row_version,
    )
    return TaskItemView.from_domain(task)
