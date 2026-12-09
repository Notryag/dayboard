from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.composition.scheduling import build_scheduling_service
from dayboard.domain.identity import UserContext
from dayboard.domain.calendar import (
    CalendarEntry,
    CalendarEntryCreate,
    CalendarTimingKind,
    Reminder,
)
from dayboard.domain.tasks import TaskItem, TaskItemCreate, TaskItemUpdate, TaskStatus


class CreateCalendarEntryInput(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    scheduled_date: date | None = None
    start_time: AwareDatetime | None = None
    end_time: AwareDatetime | None = None
    timezone: str = Field(min_length=1, max_length=64)
    participants: list[str] = Field(default_factory=list)
    reminder: Reminder | None = None
    anchor_entry_id: UUID | None = None
    expected_anchor_row_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_timing(self) -> CreateCalendarEntryInput:
        anchor_mode = self.anchor_entry_id is not None
        if anchor_mode != (self.expected_anchor_row_version is not None):
            raise ValueError(
                "anchor_entry_id and expected_anchor_row_version must be provided together"
            )
        if (
            sum(
                value is not None
                for value in (self.scheduled_date, self.start_time, self.anchor_entry_id)
            )
            != 1
        ):
            raise ValueError(
                "provide exactly one of scheduled_date, start_time, or anchor_entry_id"
            )
        if self.scheduled_date is not None and (
            self.end_time is not None or self.reminder is not None
        ):
            raise ValueError("date-only entries cannot have end_time or reminder")
        if anchor_mode and self.end_time is not None:
            raise ValueError("anchor-based entries cannot provide end_time")
        return self


class CalendarEntryToolResult(BaseModel):
    type: str = "calendar_entry_created"
    summary: str
    calendar_entry: CalendarEntry
    conflicts: list[CalendarEntry] = Field(default_factory=list)


class SearchCalendarEntriesInput(BaseModel):
    start_time: AwareDatetime
    end_time: AwareDatetime
    title_query: str | None = Field(default=None, min_length=1, max_length=240)

    @model_validator(mode="after")
    def validate_interval(self) -> SearchCalendarEntriesInput:
        if self.start_time >= self.end_time:
            raise ValueError("start_time must be before end_time")
        return self


class RescheduleCalendarEntryInput(BaseModel):
    calendar_entry_id: UUID
    new_date: date | None = None
    new_start_time: AwareDatetime | None = None
    new_end_time: AwareDatetime | None = None
    new_duration_minutes: int | None = Field(default=None, ge=1, le=10080)
    expected_row_version: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_target(self) -> RescheduleCalendarEntryInput:
        if self.new_date is not None and self.new_start_time is not None:
            raise ValueError("new_date and new_start_time cannot be combined")
        if self.new_end_time is not None and self.new_duration_minutes is not None:
            raise ValueError("new_end_time and new_duration_minutes cannot be combined")
        if (
            self.new_date is None
            and self.new_start_time is None
            and self.new_end_time is None
            and self.new_duration_minutes is None
        ):
            raise ValueError("provide at least one calendar time change")
        return self


class CalendarEntryRescheduleResult(BaseModel):
    type: str = "calendar_entry_rescheduled"
    previous_scheduled_date: date | None = None
    previous_start_time: AwareDatetime | None
    previous_end_time: AwareDatetime | None
    calendar_entry: CalendarEntry
    conflicts: list[CalendarEntry] = Field(default_factory=list)
    summary: str


class CalendarEntryChangedError(RuntimeError):
    pass


class CancelCalendarEntryInput(BaseModel):
    calendar_entry_id: UUID
    expected_row_version: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)


class CalendarEntryCancellationResult(BaseModel):
    type: str = "calendar_entry_cancelled"
    calendar_entry: CalendarEntry
    summary: str


class CreateTaskItemInput(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    due_at: AwareDatetime | None = None
    timezone: str = Field(min_length=1, max_length=64)
    reminder: Reminder | None = None


class TaskItemToolResult(BaseModel):
    type: str = "task_item_created"
    summary: str
    task_item: TaskItem


class SearchTaskItemsInput(BaseModel):
    title_query: str | None = Field(default=None, min_length=1, max_length=240)
    status: TaskStatus | None = TaskStatus.open


class UpdateTaskItemInput(BaseModel):
    task_item_id: UUID
    expected_row_version: int = Field(ge=1)
    new_title: str | None = Field(default=None, min_length=1, max_length=240)
    new_due_at: AwareDatetime | None = None
    new_status: TaskStatus | None = None

    @model_validator(mode="after")
    def validate_change(self) -> UpdateTaskItemInput:
        if self.new_title is None and self.new_due_at is None and self.new_status is None:
            raise ValueError("provide at least one task change")
        return self


class TaskItemUpdateResult(BaseModel):
    type: str = "task_item_updated"
    previous_task_item: TaskItem
    task_item: TaskItem
    summary: str


class TaskItemChangedError(RuntimeError):
    pass


def _calendar_entry_time(entry: CalendarEntry) -> str:
    if entry.start_time is not None:
        return entry.start_time.isoformat()
    assert entry.scheduled_date is not None
    return entry.scheduled_date.isoformat()


async def create_calendar_entry(
    session: AsyncSession,
    context: UserContext,
    data: CreateCalendarEntryInput,
    *,
    created_by_run_id: UUID | None = None,
    operation_key: str | None = None,
) -> CalendarEntryToolResult:
    service = build_scheduling_service(session)
    if created_by_run_id is not None:
        existing = await service.get_calendar_entry_created_by_run(
            context, created_by_run_id, operation_key
        )
        if existing is not None:
            return CalendarEntryToolResult(
                summary=(
                    f"{existing.title} on {existing.scheduled_date.isoformat()}"
                    if existing.scheduled_date
                    else f"{existing.title} at {_calendar_entry_time(existing)}"
                ),
                calendar_entry=existing,
            )
    start_time = data.start_time
    if data.anchor_entry_id is not None:
        anchor = await service.get_calendar_entry_for_update(context, data.anchor_entry_id)
        if anchor is None:
            raise LookupError("Anchor calendar entry was not found or is cancelled")
        if anchor.row_version != data.expected_anchor_row_version:
            raise CalendarEntryChangedError(
                "Anchor calendar entry changed after it was selected; search again"
            )
        if anchor.end_time is None:
            raise ValueError("Anchor calendar entry has no end time; clarification is required")
        start_time = anchor.end_time
    end_time = data.end_time or (start_time + timedelta(hours=1) if start_time else None)
    conflicts = (
        await service.list_calendar_conflicts(
            context,
            start_time=start_time,
            end_time=end_time,
            default_duration=timedelta(hours=1),
        )
        if start_time is not None and end_time is not None
        else []
    )
    entry = await service.create_calendar_entry(
        context,
        CalendarEntryCreate(
            **data.model_dump(
                exclude={
                    "start_time",
                    "end_time",
                    "anchor_entry_id",
                    "expected_anchor_row_version",
                }
            ),
            timing_kind=(
                CalendarTimingKind.anytime
                if data.scheduled_date is not None
                else CalendarTimingKind.timed
            ),
            start_time=start_time,
            end_time=end_time,
            created_by_run_id=created_by_run_id,
            created_operation_key=operation_key,
        ),
    )
    return CalendarEntryToolResult(
        summary=(
            f"{entry.title} at {_calendar_entry_time(entry)}; created with "
            f"{len(conflicts)} calendar conflict(s)."
            if conflicts
            else (
                f"{entry.title} on {entry.scheduled_date.isoformat()}"
                if entry.scheduled_date
                else f"{entry.title} at {_calendar_entry_time(entry)}"
            )
        ),
        calendar_entry=entry,
        conflicts=list(conflicts),
    )


async def search_calendar_entries(
    session: AsyncSession,
    context: UserContext,
    data: SearchCalendarEntriesInput,
    *,
    limit: int = 50,
) -> list[CalendarEntry]:
    return list(
        await build_scheduling_service(session).search_calendar_entries(
            context,
            start_time=data.start_time,
            end_time=data.end_time,
            title_query=data.title_query,
            limit=limit,
        )
    )


async def reschedule_calendar_entry(
    session: AsyncSession,
    context: UserContext,
    data: RescheduleCalendarEntryInput,
    *,
    updated_by_run_id: UUID,
    operation_key: str,
) -> CalendarEntryRescheduleResult:
    service = build_scheduling_service(session)
    repeated = await service.get_calendar_entry_updated_by_operation(
        context, updated_by_run_id, operation_key
    )
    if repeated is not None:
        return CalendarEntryRescheduleResult(
            previous_scheduled_date=repeated.scheduled_date,
            previous_start_time=repeated.start_time,
            previous_end_time=repeated.end_time,
            calendar_entry=repeated,
            summary=f"{repeated.title} is already updated",
        )

    existing = await service.get_calendar_entry(context, data.calendar_entry_id)
    if existing is None:
        raise LookupError("Calendar entry not found")
    if existing.row_version != data.expected_row_version:
        raise CalendarEntryChangedError(
            "Calendar entry changed after it was selected; search again before updating"
        )
    if existing.start_time is None:
        if data.new_start_time is None and (
            data.new_end_time is not None or data.new_duration_minutes is not None
        ):
            raise ValueError("new_end_time or new_duration_minutes requires a clock time")
        if data.new_start_time is None:
            assert data.new_date is not None
            if data.new_date == existing.scheduled_date:
                raise ValueError("calendar entry already has the requested date")
            updated = await service.reschedule_calendar_entry(
                context,
                entry_id=existing.id,
                timing_kind=CalendarTimingKind.anytime,
                scheduled_date=data.new_date,
                start_time=None,
                end_time=None,
                expected_row_version=data.expected_row_version,
                updated_by_run_id=updated_by_run_id,
                operation_key=operation_key,
            )
            if updated is None:
                raise CalendarEntryChangedError("Calendar entry changed before it could be updated")
            return CalendarEntryRescheduleResult(
                previous_scheduled_date=existing.scheduled_date,
                previous_start_time=None,
                previous_end_time=None,
                calendar_entry=updated,
                summary=f"{updated.title} moved to {_calendar_entry_time(updated)}",
            )
        duration = timedelta(hours=1)
    else:
        duration = (
            existing.end_time - existing.start_time if existing.end_time else timedelta(hours=1)
        )
    if data.new_start_time is not None:
        resolved_start_time = data.new_start_time
    elif data.new_date is not None:
        assert existing.start_time is not None
        local_start = existing.start_time.astimezone(ZoneInfo(existing.timezone))
        resolved_start_time = datetime.combine(
            data.new_date,
            local_start.time(),
            tzinfo=ZoneInfo(existing.timezone),
        )
    else:
        assert existing.start_time is not None
        resolved_start_time = existing.start_time
    resolved_end_time = (
        resolved_start_time + timedelta(minutes=data.new_duration_minutes)
        if data.new_duration_minutes is not None
        else data.new_end_time or resolved_start_time + duration
    )
    if resolved_end_time <= resolved_start_time:
        raise ValueError("new_end_time must be after the resolved start time")
    if resolved_start_time == existing.start_time and resolved_end_time == existing.end_time:
        raise ValueError("calendar entry already has the requested time range")
    conflicts = await service.list_calendar_conflicts(
        context,
        start_time=resolved_start_time,
        end_time=resolved_end_time,
        default_duration=timedelta(hours=1),
        exclude_entry_id=existing.id,
    )
    updated = await service.reschedule_calendar_entry(
        context,
        entry_id=existing.id,
        timing_kind=CalendarTimingKind.timed,
        scheduled_date=None,
        start_time=resolved_start_time,
        end_time=resolved_end_time,
        expected_row_version=data.expected_row_version,
        updated_by_run_id=updated_by_run_id,
        operation_key=operation_key,
    )
    if updated is None:
        raise CalendarEntryChangedError(
            "Calendar entry changed after it was selected; search again before updating"
        )
    assert updated.start_time is not None and updated.end_time is not None
    return CalendarEntryRescheduleResult(
        previous_scheduled_date=existing.scheduled_date,
        previous_start_time=existing.start_time,
        previous_end_time=existing.end_time,
        calendar_entry=updated,
        conflicts=list(conflicts),
        summary=(
            f"Changed {updated.title} from {_calendar_entry_time(existing)}"
            f"-{existing.end_time.isoformat() if existing.end_time else 'open'} to "
            f"{updated.start_time.isoformat()}-{updated.end_time.isoformat()} "
            f"with {len(conflicts)} conflict(s)"
        ),
    )


async def cancel_calendar_entry(
    session: AsyncSession,
    context: UserContext,
    data: CancelCalendarEntryInput,
    *,
    cancelled_by_run_id: UUID,
    operation_key: str,
) -> CalendarEntryCancellationResult:
    service = build_scheduling_service(session)
    repeated = await service.get_calendar_entry_cancelled_by_operation(
        context, cancelled_by_run_id, operation_key
    )
    if repeated is not None:
        return CalendarEntryCancellationResult(
            calendar_entry=repeated,
            summary=f"{repeated.title} is already cancelled",
        )

    existing = await service.get_calendar_entry_including_cancelled(context, data.calendar_entry_id)
    if existing is None:
        raise LookupError("Calendar entry not found")
    if existing.cancelled_at is not None:
        return CalendarEntryCancellationResult(
            calendar_entry=existing,
            summary=f"{existing.title} is already cancelled",
        )
    cancelled = await service.cancel_calendar_entry(
        context,
        entry_id=existing.id,
        expected_row_version=data.expected_row_version,
        cancelled_by_run_id=cancelled_by_run_id,
        operation_key=operation_key,
        cancellation_reason=data.reason,
    )
    if cancelled is None:
        current = await service.get_calendar_entry_including_cancelled(context, existing.id)
        if current is not None and current.cancelled_at is not None:
            return CalendarEntryCancellationResult(
                calendar_entry=current,
                summary=f"{current.title} is already cancelled",
            )
        raise CalendarEntryChangedError(
            "Calendar entry changed after it was selected; search again before cancelling"
        )
    return CalendarEntryCancellationResult(
        calendar_entry=cancelled,
        summary=f"Cancelled {cancelled.title} at {_calendar_entry_time(cancelled)}",
    )


async def create_task_item(
    session: AsyncSession,
    context: UserContext,
    data: CreateTaskItemInput,
    *,
    created_by_run_id: UUID | None = None,
    operation_key: str | None = None,
) -> TaskItemToolResult:
    service = build_scheduling_service(session)
    if created_by_run_id is not None:
        existing = await service.get_task_item_created_by_run(
            context, created_by_run_id, operation_key
        )
        if existing is not None:
            return TaskItemToolResult(
                summary=(
                    existing.title
                    if existing.due_at is None
                    else f"{existing.title} due {existing.due_at.isoformat()}"
                ),
                task_item=existing,
            )
    task = await service.create_task_item(
        context,
        TaskItemCreate(
            **data.model_dump(),
            created_by_run_id=created_by_run_id,
            created_operation_key=operation_key,
        ),
    )
    return TaskItemToolResult(
        summary=task.title
        if task.due_at is None
        else f"{task.title} due {task.due_at.isoformat()}",
        task_item=task,
    )


async def search_task_items(
    session: AsyncSession,
    context: UserContext,
    data: SearchTaskItemsInput,
    *,
    limit: int = 50,
) -> list[TaskItem]:
    return list(
        await build_scheduling_service(session).search_task_items(
            context, title_query=data.title_query, status=data.status, limit=limit
        )
    )


async def update_task_item(
    session: AsyncSession,
    context: UserContext,
    data: UpdateTaskItemInput,
    *,
    updated_by_run_id: UUID,
    operation_key: str,
) -> TaskItemUpdateResult:
    service = build_scheduling_service(session)
    repeated = await service.get_task_item_updated_by_operation(
        context, updated_by_run_id, operation_key
    )
    if repeated is not None:
        return TaskItemUpdateResult(
            previous_task_item=repeated,
            task_item=repeated,
            summary=f"{repeated.title} was already updated",
        )

    existing = await service.get_task_item(context, data.task_item_id)
    if existing is None:
        raise LookupError("Task item not found")
    updated = await service.update_task_item(
        context,
        task_id=existing.id,
        expected_row_version=data.expected_row_version,
        data=TaskItemUpdate(
            title=data.new_title,
            due_at=data.new_due_at,
            status=data.new_status,
            updated_by_run_id=updated_by_run_id,
            updated_operation_key=operation_key,
        ),
    )
    if updated is None:
        raise TaskItemChangedError(
            "Task item changed after it was selected; search again before updating"
        )
    return TaskItemUpdateResult(
        previous_task_item=existing,
        task_item=updated,
        summary=f"Updated {updated.title} ({updated.status.value})",
    )
