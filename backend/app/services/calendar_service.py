from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from app.domain.calendar import CalendarEntry, CalendarEntryCreate, CalendarTimingKind
from app.domain.errors import ScheduleItemConflictError
from app.domain.identity import UserContext
from app.repositories.calendar_repository import CalendarEntryRepository
from app.repositories.reminder_repository import ReminderDeliveryRepository
from app.schemas.calendar import (
    CalendarEntryCancellationResult,
    CalendarEntryRescheduleResult,
    CalendarEntryToolResult,
    CalendarEntryView,
    CancelCalendarEntryInput,
    CreateCalendarEntryInput,
    RescheduleCalendarEntryInput,
    SearchCalendarEntriesInput,
)
from app.schemas.scheduling import SchedulePage
from app.services.reminder_service import sync_reminder
from app.services.schedule_queries import (
    InvalidScheduleCursor,
    InvalidScheduleRange,
    cursor_datetime,
    decode_cursor,
    encode_cursor,
    validate_aware_range,
)
from app.timezones import resolve_local_date_window


class CalendarEntryNotFoundError(LookupError):
    pass


class CalendarEntryChangedError(RuntimeError):
    pass


def _calendar_entry_time(entry: CalendarEntry) -> str:
    if entry.start_time is not None:
        return entry.start_time.isoformat()
    assert entry.scheduled_date is not None
    return entry.scheduled_date.isoformat()


def _rescheduled_times(
    existing: CalendarEntry, data: RescheduleCalendarEntryInput
) -> tuple[datetime, datetime]:
    start = data.new_start_time or existing.start_time
    if start is None:
        raise ValueError("new_end_time or new_duration_minutes requires a clock time")
    if data.new_date is not None:
        zone = ZoneInfo(existing.timezone)
        start = datetime.combine(data.new_date, start.astimezone(zone).time(), tzinfo=zone)

    if data.new_duration_minutes is not None:
        end = start + timedelta(minutes=data.new_duration_minutes)
    elif data.new_end_time is not None:
        end = data.new_end_time
    elif existing.start_time is not None and existing.end_time is not None:
        end = start + (existing.end_time - existing.start_time)
    else:
        end = start + timedelta(hours=1)

    if end <= start:
        raise ValueError("new_end_time must be after the resolved start time")
    if start == existing.start_time and end == existing.end_time:
        raise ValueError("calendar entry already has the requested time range")
    return start, end


def _exclusive_local_end_date(value: datetime, timezone: str) -> date:
    local = value.astimezone(ZoneInfo(timezone))
    if local.timetz().replace(tzinfo=None) == time.min:
        return local.date()
    return local.date() + timedelta(days=1)


@dataclass(kw_only=True)
class CalendarService:
    calendar_entries: CalendarEntryRepository
    reminders: ReminderDeliveryRepository

    async def list_calendar_entries(
        self,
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
        validate_aware_range(start_time, end_time, "from", "to")
        cursor_start = None
        cursor_id = None
        if cursor:
            payload = decode_cursor(cursor, "calendar")
            try:
                cursor_start = cursor_datetime(payload["start_time"])
                cursor_id = UUID(payload["id"])
            except (KeyError, TypeError, ValueError, InvalidScheduleCursor) as exc:
                raise InvalidScheduleCursor("Invalid pagination cursor") from exc
        entries = await self.calendar_entries.list_page(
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
            next_cursor = encode_cursor(
                {"kind": "calendar", "start_time": cursor_time.isoformat(), "id": str(last.id)}
            )
        return SchedulePage(
            items=[CalendarEntryView.from_domain(entry) for entry in page_entries],
            next_cursor=next_cursor,
        )

    async def create_calendar_entry(
        self,
        context: UserContext,
        data: CalendarEntryCreate,
    ) -> CalendarEntry:
        entry = await self.calendar_entries.create(context, data)
        await sync_reminder(self.reminders, context, entry)
        return entry

    async def create_calendar_entry_from_agent(
        self,
        context: UserContext,
        data: CreateCalendarEntryInput,
        *,
        created_by_run_id: UUID | None = None,
        operation_key: str | None = None,
    ) -> CalendarEntryToolResult:
        if created_by_run_id is not None:
            existing = await self.calendar_entries.get_by_created_run(
                context, created_by_run_id, operation_key
            )
            if existing is not None:
                return CalendarEntryToolResult(calendar_entry=existing)
        start_time = data.start_time
        if data.anchor_entry_id is not None:
            anchor = await self.calendar_entries.get_for_update(context, data.anchor_entry_id)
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
            await self.calendar_entries.list_overlapping(
                context,
                start_time=start_time,
                end_time=end_time,
                default_duration=timedelta(hours=1),
            )
            if start_time is not None and end_time is not None
            else []
        )
        entry = await self.create_calendar_entry(
            context,
            CalendarEntryCreate(
                title=data.title,
                scheduled_date=data.scheduled_date,
                timezone=data.timezone,
                participants=data.participants,
                reminder=data.reminder,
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
        return CalendarEntryToolResult(calendar_entry=entry, conflicts=conflicts)

    async def search_calendar_entries(
        self,
        context: UserContext,
        data: SearchCalendarEntriesInput,
        *,
        limit: int = 50,
    ) -> list[CalendarEntry]:
        local_zone = ZoneInfo(context.timezone)
        local_end = data.end_time.astimezone(local_zone)
        return await self.calendar_entries.search_active(
            context,
            start_time=data.start_time,
            end_time=data.end_time,
            start_date=data.start_time.astimezone(local_zone).date(),
            end_date=(
                local_end.date()
                if local_end.timetz().replace(tzinfo=None) == time.min
                else local_end.date() + timedelta(days=1)
            ),
            title_query=data.title_query,
            limit=limit,
        )

    async def get_calendar_entry(
        self,
        context: UserContext,
        entry_id: UUID,
    ) -> CalendarEntry | None:
        return await self.calendar_entries.get(context, entry_id)

    async def reschedule_calendar_entry(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        timing_kind: CalendarTimingKind,
        scheduled_date: date | None,
        start_time: datetime | None,
        end_time: datetime | None,
        expected_row_version: int,
        updated_by_run_id: UUID,
        operation_key: str,
    ) -> CalendarEntry | None:
        entry = await self.calendar_entries.reschedule(
            context,
            entry_id=entry_id,
            timing_kind=timing_kind,
            scheduled_date=scheduled_date,
            start_time=start_time,
            end_time=end_time,
            expected_row_version=expected_row_version,
            updated_by_run_id=updated_by_run_id,
            operation_key=operation_key,
        )
        if entry is not None:
            await sync_reminder(self.reminders, context, entry)
        return entry

    async def reschedule_calendar_entry_from_agent(
        self,
        context: UserContext,
        data: RescheduleCalendarEntryInput,
        *,
        updated_by_run_id: UUID,
        operation_key: str,
    ) -> CalendarEntryRescheduleResult:
        repeated = await self.calendar_entries.get_by_updated_operation(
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

        existing = await self._require_calendar_entry(context, data.calendar_entry_id)
        if existing.row_version != data.expected_row_version:
            raise CalendarEntryChangedError(
                "Calendar entry changed after it was selected; search again before updating"
            )
        date_only = existing.start_time is None and data.new_start_time is None
        if date_only:
            if data.new_end_time is not None or data.new_duration_minutes is not None:
                raise ValueError("new_end_time or new_duration_minutes requires a clock time")
            if data.new_date == existing.scheduled_date:
                raise ValueError("calendar entry already has the requested date")
            start = end = None
            conflicts = []
        else:
            start, end = _rescheduled_times(existing, data)
            conflicts = await self.calendar_entries.list_overlapping(
                context,
                start_time=start,
                end_time=end,
                default_duration=timedelta(hours=1),
                exclude_entry_id=existing.id,
            )

        updated = await self.reschedule_calendar_entry(
            context,
            entry_id=existing.id,
            timing_kind=CalendarTimingKind.anytime if date_only else CalendarTimingKind.timed,
            scheduled_date=data.new_date if date_only else None,
            start_time=start,
            end_time=end,
            expected_row_version=data.expected_row_version,
            updated_by_run_id=updated_by_run_id,
            operation_key=operation_key,
        )
        if updated is None:
            if date_only:
                raise CalendarEntryChangedError("Calendar entry changed before it could be updated")
            raise CalendarEntryChangedError(
                "Calendar entry changed after it was selected; search again before updating"
            )
        if date_only:
            summary = f"{updated.title} moved to {_calendar_entry_time(updated)}"
        else:
            assert updated.start_time is not None and updated.end_time is not None
            summary = (
                f"Changed {updated.title} from {_calendar_entry_time(existing)}"
                f"-{existing.end_time.isoformat() if existing.end_time else 'open'} to "
                f"{updated.start_time.isoformat()}-{updated.end_time.isoformat()} "
                f"with {len(conflicts)} conflict(s)"
            )
        return CalendarEntryRescheduleResult(
            previous_scheduled_date=existing.scheduled_date,
            previous_start_time=existing.start_time,
            previous_end_time=existing.end_time,
            calendar_entry=updated,
            conflicts=conflicts,
            summary=summary,
        )

    async def cancel_calendar_entry_from_agent(
        self,
        context: UserContext,
        data: CancelCalendarEntryInput,
        *,
        cancelled_by_run_id: UUID,
        operation_key: str,
    ) -> CalendarEntryCancellationResult:
        repeated = await self.calendar_entries.get_by_cancelled_operation(
            context, cancelled_by_run_id, operation_key
        )
        if repeated is not None:
            return CalendarEntryCancellationResult(
                calendar_entry=repeated,
                summary=f"{repeated.title} is already cancelled",
            )

        existing = await self.calendar_entries.get_including_cancelled(
            context, data.calendar_entry_id
        )
        if existing is None:
            raise CalendarEntryNotFoundError("Calendar entry not found")
        if existing.cancelled_at is not None:
            return CalendarEntryCancellationResult(
                calendar_entry=existing,
                summary=f"{existing.title} is already cancelled",
            )
        cancelled = await self.calendar_entries.cancel(
            context,
            entry_id=existing.id,
            expected_row_version=data.expected_row_version,
            cancelled_by_run_id=cancelled_by_run_id,
            operation_key=operation_key,
            cancellation_reason=data.reason,
        )
        if cancelled is None:
            current = await self.calendar_entries.get_including_cancelled(context, existing.id)
            if current is not None and current.cancelled_at is not None:
                return CalendarEntryCancellationResult(
                    calendar_entry=current,
                    summary=f"{current.title} is already cancelled",
                )
            raise CalendarEntryChangedError(
                "Calendar entry changed after it was selected; search again before cancelling"
            )
        await sync_reminder(self.reminders, context, cancelled)
        return CalendarEntryCancellationResult(
            calendar_entry=cancelled,
            summary=f"Cancelled {cancelled.title} at {_calendar_entry_time(cancelled)}",
        )

    async def cancel_calendar_entry_from_ui(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        expected_row_version: int,
    ) -> CalendarEntry:
        await self._require_calendar_entry(context, entry_id)
        entry = await self.calendar_entries.cancel_from_ui(
            context,
            entry_id=entry_id,
            expected_row_version=expected_row_version,
        )
        if entry is None:
            raise ScheduleItemConflictError("Calendar entry changed before this operation")
        await sync_reminder(self.reminders, context, entry)
        return entry

    async def complete_calendar_entry_from_ui(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        expected_row_version: int,
    ) -> CalendarEntry:
        current = await self._require_calendar_entry(context, entry_id)
        if current.completed_at is not None:
            return current
        entry = await self.calendar_entries.complete_from_ui(
            context,
            entry_id=entry_id,
            expected_row_version=expected_row_version,
        )
        if entry is None:
            raise ScheduleItemConflictError("Calendar entry changed before this operation")
        await sync_reminder(self.reminders, context, entry)
        return entry

    async def reopen_calendar_entry_from_ui(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        expected_row_version: int,
    ) -> CalendarEntry:
        current = await self._require_calendar_entry(context, entry_id)
        if current.completed_at is None:
            return current
        entry = await self.calendar_entries.reopen_from_ui(
            context,
            entry_id=entry_id,
            expected_row_version=expected_row_version,
        )
        if entry is None:
            raise ScheduleItemConflictError("Calendar entry changed before this operation")
        await sync_reminder(self.reminders, context, entry)
        return entry

    async def update_calendar_entry_from_ui(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        title: str,
        timing_kind: CalendarTimingKind,
        scheduled_date: date | None,
        start_time: datetime | None,
        end_time: datetime | None,
        expected_row_version: int,
    ) -> CalendarEntry:
        await self._require_calendar_entry(context, entry_id)
        entry = await self.calendar_entries.update_from_ui(
            context,
            entry_id=entry_id,
            title=title,
            timing_kind=timing_kind,
            scheduled_date=scheduled_date,
            start_time=start_time,
            end_time=end_time,
            expected_row_version=expected_row_version,
        )
        if entry is None:
            raise ScheduleItemConflictError("Calendar entry changed before this operation")
        await sync_reminder(self.reminders, context, entry)
        return entry

    async def _require_calendar_entry(self, context: UserContext, entry_id: UUID) -> CalendarEntry:
        entry = await self.get_calendar_entry(context, entry_id)
        if entry is None:
            raise CalendarEntryNotFoundError("Calendar entry not found")
        return entry
