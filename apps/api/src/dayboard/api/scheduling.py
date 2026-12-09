from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from dayboard.domain.identity import UserContext
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.api.auth import get_user_context
from dayboard.api.errors import ApiProblem
from dayboard.app.schedule_queries import (
    CalendarEntryView,
    InvalidScheduleCursor,
    SchedulePage,
    TaskItemView,
)
from dayboard.composition.scheduling import (
    build_schedule_query_service,
    build_scheduling_services,
)
from dayboard.db.session import get_session
from dayboard.domain.calendar import CalendarTimingKind
from dayboard.domain.tasks import TaskStatus
from dayboard.timezones import resolve_local_date_window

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


def _validate_aware_range(
    start: datetime | None,
    end: datetime | None,
    start_name: str,
    end_name: str,
) -> None:
    for value, name in ((start, start_name), (end, end_name)):
        if value is not None and value.utcoffset() is None:
            raise HTTPException(status_code=422, detail=f"{name} must include a timezone offset")
    if start is not None and end is not None and start >= end:
        raise HTTPException(status_code=422, detail=f"{start_name} must be before {end_name}")


@router.get("/api/calendar-entries", response_model=SchedulePage[CalendarEntryView])
async def list_calendar_entries(
    calendar_status: Literal["current", "scheduled", "completed", "cancelled", "all"] = Query(
        default="current", alias="status"
    ),
    period: Literal["today", "tomorrow"] | None = Query(default=None),
    selected_date: date | None = Query(default=None, alias="date"),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    cursor: str | None = Query(default=None, min_length=1, max_length=1000),
    limit: int = Query(default=50, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> SchedulePage[CalendarEntryView]:
    if period is not None and selected_date is not None:
        raise HTTPException(status_code=422, detail="period cannot be combined with date")
    if (period is not None or selected_date is not None) and (
        from_time is not None or to_time is not None
    ):
        parameter = "period" if period is not None else "date"
        raise HTTPException(
            status_code=422,
            detail=f"{parameter} cannot be combined with from or to",
        )
    if period is not None:
        local_today = datetime.now(ZoneInfo(user_context.timezone)).date()
        selected_date = local_today + timedelta(days=0 if period == "today" else 1)
    if selected_date is not None:
        from_time, to_time = resolve_local_date_window(
            selected_date,
            selected_date,
            user_context.timezone,
        )
    _validate_aware_range(from_time, to_time, "from", "to")
    try:
        return await build_schedule_query_service(session).list_calendar_entries(
            user_context,
            status=calendar_status,
            start_time=from_time,
            end_time=to_time,
            cursor=cursor,
            limit=limit,
        )
    except InvalidScheduleCursor as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/api/task-items", response_model=SchedulePage[TaskItemView])
async def list_task_items(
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
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> SchedulePage[TaskItemView]:
    if selected_date is not None and (due_from is not None or due_to is not None):
        raise HTTPException(
            status_code=422,
            detail="date cannot be combined with due_from or due_to",
        )
    if selected_date is not None and due_kind == "undated":
        raise HTTPException(
            status_code=422,
            detail="date cannot be combined with due_kind=undated",
        )
    if due_kind == "undated" and (due_from is not None or due_to is not None):
        raise HTTPException(
            status_code=422,
            detail="due_kind=undated cannot be combined with due_from or due_to",
        )
    if selected_date is not None:
        due_from, due_to = resolve_local_date_window(
            selected_date,
            selected_date,
            user_context.timezone,
        )
        due_kind = "dated"
    _validate_aware_range(due_from, due_to, "due_from", "due_to")
    resolved_status = None if task_status == "all" else TaskStatus(task_status)
    try:
        return await build_schedule_query_service(session).list_task_items(
            user_context,
            status=resolved_status,
            due_kind=due_kind,
            due_from=due_from,
            due_to=due_to,
            cursor=cursor,
            limit=limit,
        )
    except InvalidScheduleCursor as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/api/calendar-entries/{entry_id}/cancel", response_model=CalendarEntryView)
async def cancel_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    scope = build_scheduling_services(session)
    service = scope.scheduling
    current = await service.get_calendar_entry(user_context, entry_id)
    if current is None:
        raise ApiProblem(
            status_code=404,
            code="CALENDAR_ENTRY_NOT_FOUND",
            message="Calendar entry not found",
        )
    entry = await service.cancel_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    if entry is None:
        raise ApiProblem(
            status_code=409,
            code="SCHEDULE_ITEM_CONFLICT",
            message="Calendar entry changed before this operation",
        )
    await scope.unit_of_work.commit()
    return CalendarEntryView.from_domain(entry)


@router.post("/api/calendar-entries/{entry_id}/complete", response_model=CalendarEntryView)
async def complete_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    scope = build_scheduling_services(session)
    service = scope.scheduling
    current = await service.get_calendar_entry(user_context, entry_id)
    if current is None:
        raise ApiProblem(
            status_code=404,
            code="CALENDAR_ENTRY_NOT_FOUND",
            message="Calendar entry not found",
        )
    if current.completed_at is not None:
        return CalendarEntryView.from_domain(current)
    entry = await service.complete_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    if entry is None:
        raise ApiProblem(
            status_code=409,
            code="SCHEDULE_ITEM_CONFLICT",
            message="Calendar entry changed before this operation",
        )
    await scope.unit_of_work.commit()
    return CalendarEntryView.from_domain(entry)


@router.post("/api/calendar-entries/{entry_id}/reopen", response_model=CalendarEntryView)
async def reopen_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    scope = build_scheduling_services(session)
    service = scope.scheduling
    current = await service.get_calendar_entry(user_context, entry_id)
    if current is None:
        raise ApiProblem(
            status_code=404,
            code="CALENDAR_ENTRY_NOT_FOUND",
            message="Calendar entry not found",
        )
    if current.completed_at is None:
        return CalendarEntryView.from_domain(current)
    entry = await service.reopen_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    if entry is None:
        raise ApiProblem(
            status_code=409,
            code="SCHEDULE_ITEM_CONFLICT",
            message="Calendar entry changed before this operation",
        )
    await scope.unit_of_work.commit()
    return CalendarEntryView.from_domain(entry)


@router.put("/api/calendar-entries/{entry_id}", response_model=CalendarEntryView)
async def update_calendar_entry_from_ui(
    entry_id: UUID,
    body: CalendarEntryUpdateRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    scope = build_scheduling_services(session)
    service = scope.scheduling
    current = await service.get_calendar_entry(user_context, entry_id)
    if current is None:
        raise ApiProblem(
            status_code=404,
            code="CALENDAR_ENTRY_NOT_FOUND",
            message="Calendar entry not found",
        )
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
    if entry is None:
        raise ApiProblem(
            status_code=409,
            code="SCHEDULE_ITEM_CONFLICT",
            message="Calendar entry changed before this operation",
        )
    await scope.unit_of_work.commit()
    return CalendarEntryView.from_domain(entry)


async def _set_task_status_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    target_status: TaskStatus,
    session: AsyncSession,
    user_context: UserContext,
) -> TaskItemView:
    scope = build_scheduling_services(session)
    service = scope.scheduling
    current = await service.get_task_item(user_context, task_id)
    if current is None:
        raise ApiProblem(
            status_code=404,
            code="TASK_ITEM_NOT_FOUND",
            message="Task item not found",
        )
    if current.status == target_status:
        return TaskItemView.from_domain(current)
    task = await service.set_task_status_from_ui(
        user_context,
        task_id=task_id,
        status=target_status,
        expected_row_version=body.expected_row_version,
    )
    if task is None:
        raise ApiProblem(
            status_code=409,
            code="SCHEDULE_ITEM_CONFLICT",
            message="Task item changed before this operation",
        )
    await scope.unit_of_work.commit()
    return TaskItemView.from_domain(task)


@router.post("/api/task-items/{task_id}/complete", response_model=TaskItemView)
async def complete_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    return await _set_task_status_from_ui(
        task_id,
        body,
        TaskStatus.completed,
        session,
        user_context,
    )


@router.post("/api/task-items/{task_id}/reopen", response_model=TaskItemView)
async def reopen_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    scope = build_scheduling_services(session)
    service = scope.scheduling
    current = await service.get_task_item(user_context, task_id)
    if current is None:
        raise ApiProblem(
            status_code=404,
            code="TASK_ITEM_NOT_FOUND",
            message="Task item not found",
        )
    if current.status == TaskStatus.open:
        return TaskItemView.from_domain(current)
    if current.status != TaskStatus.completed:
        raise ApiProblem(
            status_code=409,
            code="SCHEDULE_ITEM_CONFLICT",
            message="Only completed task items can be reopened",
        )
    task = await service.set_task_status_from_ui(
        user_context,
        task_id=task_id,
        status=TaskStatus.open,
        expected_row_version=body.expected_row_version,
    )
    if task is None:
        raise ApiProblem(
            status_code=409,
            code="SCHEDULE_ITEM_CONFLICT",
            message="Task item changed before this operation",
        )
    await scope.unit_of_work.commit()
    return TaskItemView.from_domain(task)


@router.put("/api/task-items/{task_id}", response_model=TaskItemView)
async def update_task_item_from_ui(
    task_id: UUID,
    body: TaskItemUpdateRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    scope = build_scheduling_services(session)
    service = scope.scheduling
    current = await service.get_task_item(user_context, task_id)
    if current is None:
        raise ApiProblem(
            status_code=404,
            code="TASK_ITEM_NOT_FOUND",
            message="Task item not found",
        )
    task = await service.update_task_item_from_ui(
        user_context,
        task_id=task_id,
        title=body.title,
        due_at=body.due_at,
        expected_row_version=body.expected_row_version,
    )
    if task is None:
        raise ApiProblem(
            status_code=409,
            code="SCHEDULE_ITEM_CONFLICT",
            message="Task item changed before this operation",
        )
    await scope.unit_of_work.commit()
    return TaskItemView.from_domain(task)


@router.post("/api/task-items/{task_id}/cancel", response_model=TaskItemView)
async def cancel_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    return await _set_task_status_from_ui(
        task_id,
        body,
        TaskStatus.cancelled,
        session,
        user_context,
    )
