from __future__ import annotations

import base64
import binascii
from datetime import UTC, date, datetime, time, timedelta
import json
from typing import Generic, Literal, TypeVar
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from dayboard.db.scheduling_repositories import CalendarEntryRepository, TaskItemRepository
from dayboard.domain.calendar import CalendarEntry, CalendarTimingKind, Reminder
from dayboard.domain.identity import UserContext
from dayboard.domain.tasks import TaskItem, TaskStatus
from dayboard.timezones import resolve_local_date_window


class InvalidScheduleCursor(ValueError):
    pass


class InvalidScheduleRange(ValueError):
    pass


def _validate_aware_range(
    start: datetime | None,
    end: datetime | None,
    start_name: str,
    end_name: str,
) -> None:
    for value, name in ((start, start_name), (end, end_name)):
        if value is not None and value.utcoffset() is None:
            raise InvalidScheduleRange(f"{name} must include a timezone offset")
    if start is not None and end is not None and start >= end:
        raise InvalidScheduleRange(f"{start_name} must be before {end_name}")


class CalendarEntryView(BaseModel):
    id: UUID
    row_version: int
    title: str
    timing_kind: CalendarTimingKind
    scheduled_date: date | None
    start_time: datetime | None
    end_time: datetime | None
    timezone: str
    participants: list[str]
    reminder: Reminder | None
    status: Literal["scheduled", "completed", "cancelled"]
    created_by_run_id: UUID | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, entry: CalendarEntry) -> CalendarEntryView:
        return cls.model_validate(
            {
                **entry.model_dump(),
                "status": (
                    "cancelled"
                    if entry.cancelled_at is not None
                    else "completed"
                    if entry.completed_at is not None
                    else "scheduled"
                ),
            }
        )


class TaskItemView(BaseModel):
    id: UUID
    row_version: int
    title: str
    due_at: datetime | None
    timezone: str
    reminder: Reminder | None
    status: TaskStatus
    created_by_run_id: UUID | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_domain(cls, task: TaskItem) -> TaskItemView:
        return cls.model_validate(task, from_attributes=True)


ItemT = TypeVar("ItemT")


class SchedulePage(BaseModel, Generic[ItemT]):
    items: list[ItemT]
    next_cursor: str | None = None


def _encode_cursor(payload: dict[str, str | bool | None]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str, expected_kind: str) -> dict:
    try:
        padding = "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(cursor + padding))
        if not isinstance(payload, dict) or payload.get("kind") != expected_kind:
            raise ValueError
        return payload
    except (ValueError, TypeError, json.JSONDecodeError, binascii.Error, UnicodeDecodeError) as exc:
        raise InvalidScheduleCursor("Invalid pagination cursor") from exc


def _cursor_datetime(value: object) -> datetime:
    if not isinstance(value, str):
        raise InvalidScheduleCursor("Invalid pagination cursor")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise InvalidScheduleCursor("Invalid pagination cursor") from exc
    if parsed.utcoffset() is None:
        raise InvalidScheduleCursor("Invalid pagination cursor")
    return parsed


def _exclusive_local_end_date(value: datetime, timezone: str) -> date:
    local = value.astimezone(ZoneInfo(timezone))
    if local.timetz().replace(tzinfo=None) == time.min:
        return local.date()
    return local.date() + timedelta(days=1)


async def list_calendar_entries(
    calendar_entries: CalendarEntryRepository,
    context: UserContext,
    *,
    status: Literal["current", "scheduled", "completed", "cancelled", "all"],
    period: Literal["today", "tomorrow"] | None,
    selected_date: date | None,
    start_time: datetime | None,
    end_time: datetime | None,
    cursor: str | None,
    limit: int,
) -> SchedulePage[CalendarEntryView]:
    if period is not None and selected_date is not None:
        raise InvalidScheduleRange("period cannot be combined with date")
    if (period is not None or selected_date is not None) and (
        start_time is not None or end_time is not None
    ):
        parameter = "period" if period is not None else "date"
        raise InvalidScheduleRange(f"{parameter} cannot be combined with from or to")
    if period is not None:
        local_today = datetime.now(ZoneInfo(context.timezone)).date()
        selected_date = local_today + timedelta(days=0 if period == "today" else 1)
    if selected_date is not None:
        start_time, end_time = resolve_local_date_window(
            selected_date,
            selected_date,
            context.timezone,
        )
    _validate_aware_range(start_time, end_time, "from", "to")
    cursor_start = None
    cursor_id = None
    if cursor:
        payload = _decode_cursor(cursor, "calendar")
        try:
            cursor_start = _cursor_datetime(payload["start_time"])
            cursor_id = UUID(payload["id"])
        except (KeyError, TypeError, ValueError, InvalidScheduleCursor) as exc:
            raise InvalidScheduleCursor("Invalid pagination cursor") from exc
    entries = await calendar_entries.list_page(
        context,
        status=status,
        start_time=start_time,
        end_time=end_time,
        start_date=(
            start_time.astimezone(ZoneInfo(context.timezone)).date() if start_time else None
        ),
        end_date=(_exclusive_local_end_date(end_time, context.timezone) if end_time else None),
        cursor_start_time=cursor_start,
        cursor_id=cursor_id,
        limit=limit + 1,
    )
    has_more = len(entries) > limit
    page_entries = entries[:limit]
    next_cursor = None
    if has_more:
        last = page_entries[-1]
        if last.start_time is not None:
            cursor_time = last.start_time
        else:
            assert last.scheduled_date is not None
            cursor_time = datetime.combine(last.scheduled_date, time.min, tzinfo=UTC)
        next_cursor = _encode_cursor(
            {"kind": "calendar", "start_time": cursor_time.isoformat(), "id": str(last.id)}
        )
    return SchedulePage(
        items=[CalendarEntryView.from_domain(entry) for entry in page_entries],
        next_cursor=next_cursor,
    )


async def list_task_items(
    task_items: TaskItemRepository,
    context: UserContext,
    *,
    status: TaskStatus | None,
    due_kind: Literal["all", "dated", "undated"],
    selected_date: date | None,
    due_from: datetime | None,
    due_to: datetime | None,
    cursor: str | None,
    limit: int,
) -> SchedulePage[TaskItemView]:
    if selected_date is not None and (due_from is not None or due_to is not None):
        raise InvalidScheduleRange("date cannot be combined with due_from or due_to")
    if selected_date is not None and due_kind == "undated":
        raise InvalidScheduleRange("date cannot be combined with due_kind=undated")
    if due_kind == "undated" and (due_from is not None or due_to is not None):
        raise InvalidScheduleRange("due_kind=undated cannot be combined with due_from or due_to")
    if selected_date is not None:
        due_from, due_to = resolve_local_date_window(selected_date, selected_date, context.timezone)
        due_kind = "dated"
    _validate_aware_range(due_from, due_to, "due_from", "due_to")
    cursor_due = None
    cursor_created = None
    cursor_id = None
    cursor_has_due = None
    if cursor:
        payload = _decode_cursor(cursor, "task")
        try:
            cursor_has_due = payload["has_due_at"]
            if not isinstance(cursor_has_due, bool):
                raise InvalidScheduleCursor("Invalid pagination cursor")
            cursor_due = _cursor_datetime(payload["due_at"]) if cursor_has_due else None
            cursor_created = _cursor_datetime(payload["created_at"])
            cursor_id = UUID(payload["id"])
        except (KeyError, TypeError, ValueError, InvalidScheduleCursor) as exc:
            raise InvalidScheduleCursor("Invalid pagination cursor") from exc
    tasks = await task_items.list_page(
        context,
        status=status,
        due_kind=due_kind,
        due_from=due_from,
        due_to=due_to,
        cursor_due_at=cursor_due,
        cursor_created_at=cursor_created,
        cursor_id=cursor_id,
        cursor_has_due_at=cursor_has_due,
        limit=limit + 1,
    )
    has_more = len(tasks) > limit
    page_tasks = tasks[:limit]
    next_cursor = None
    if has_more:
        last = page_tasks[-1]
        next_cursor = _encode_cursor(
            {
                "kind": "task",
                "has_due_at": last.due_at is not None,
                "due_at": last.due_at.isoformat() if last.due_at else None,
                "created_at": last.created_at.isoformat(),
                "id": str(last.id),
            }
        )
    return SchedulePage(
        items=[TaskItemView.from_domain(task) for task in page_tasks],
        next_cursor=next_cursor,
    )
