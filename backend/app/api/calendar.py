from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.dependencies.auth import get_user_context
from app.dependencies.scheduling import CalendarDep
from app.dependencies.session import commit_on_success
from app.domain.calendar import CalendarTimingKind
from app.domain.identity import UserContext
from app.schemas.calendar import CalendarEntryUpdateRequest, CalendarEntryView
from app.schemas.scheduling import ScheduleMutationRequest, SchedulePage

router = APIRouter(prefix="/api/calendar-entries")


@router.get("", response_model=SchedulePage[CalendarEntryView])
async def list_calendar_entries(
    service: CalendarDep,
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


@router.post(
    "/{entry_id}/cancel", response_model=CalendarEntryView, dependencies=[commit_on_success]
)
async def cancel_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    service: CalendarDep,
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    entry = await service.cancel_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    return CalendarEntryView.from_domain(entry)


@router.post(
    "/{entry_id}/complete", response_model=CalendarEntryView, dependencies=[commit_on_success]
)
async def complete_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    service: CalendarDep,
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    entry = await service.complete_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    return CalendarEntryView.from_domain(entry)


@router.post(
    "/{entry_id}/reopen", response_model=CalendarEntryView, dependencies=[commit_on_success]
)
async def reopen_calendar_entry_from_ui(
    entry_id: UUID,
    body: ScheduleMutationRequest,
    service: CalendarDep,
    user_context: UserContext = Depends(get_user_context),
) -> CalendarEntryView:
    entry = await service.reopen_calendar_entry_from_ui(
        user_context,
        entry_id=entry_id,
        expected_row_version=body.expected_row_version,
    )
    return CalendarEntryView.from_domain(entry)


@router.put("/{entry_id}", response_model=CalendarEntryView, dependencies=[commit_on_success])
async def update_calendar_entry_from_ui(
    entry_id: UUID,
    body: CalendarEntryUpdateRequest,
    service: CalendarDep,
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
