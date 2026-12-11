from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from dayboard.app.schedule_queries import (
    CalendarEntryView,
    SchedulePage,
    TaskItemView,
    list_calendar_entries,
    list_task_items,
)
from dayboard.db.reminder_repositories import ReminderDeliveryRepository
from dayboard.db.scheduling_repositories import CalendarEntryRepository, TaskItemRepository
from dayboard.domain.calendar import CalendarEntry, CalendarEntryCreate, CalendarTimingKind
from dayboard.domain.identity import UserContext
from dayboard.domain.reminders import CALENDAR_REMINDER_DELIVERY_GRACE, ReminderSourceType
from dayboard.domain.tasks import TaskItem, TaskItemCreate, TaskItemUpdate, TaskStatus


class CalendarEntryNotFoundError(LookupError):
    pass


class TaskItemNotFoundError(LookupError):
    pass


class ScheduleItemConflictError(RuntimeError):
    pass


class SchedulingService:
    def __init__(
        self,
        *,
        calendar_entries: CalendarEntryRepository,
        task_items: TaskItemRepository,
        reminders: ReminderDeliveryRepository,
    ) -> None:
        self.calendar_entries = calendar_entries
        self.task_items = task_items
        self.reminders = reminders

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
        return await list_calendar_entries(
            self.calendar_entries,
            context,
            status=status,
            period=period,
            selected_date=selected_date,
            start_time=start_time,
            end_time=end_time,
            cursor=cursor,
            limit=limit,
        )

    async def list_task_items(
        self,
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
        return await list_task_items(
            self.task_items,
            context,
            status=status,
            due_kind=due_kind,
            selected_date=selected_date,
            due_from=due_from,
            due_to=due_to,
            cursor=cursor,
            limit=limit,
        )

    async def _sync_calendar_reminder(
        self,
        context: UserContext,
        entry: CalendarEntry,
    ) -> None:
        active = (
            entry.start_time is not None
            and entry.start_time + CALENDAR_REMINDER_DELIVERY_GRACE >= datetime.now(UTC)
            and entry.completed_at is None
            and entry.cancelled_at is None
        )
        reminder = entry.reminder if active else None
        scheduled_for = (
            entry.start_time - reminder.as_timedelta()
            if reminder is not None and entry.start_time is not None
            else None
        )
        payload: dict[str, object] | None = (
            {
                "title": entry.title,
                "source_type": ReminderSourceType.calendar_entry.value,
                "source_id": str(entry.id),
                "occurs_at": entry.start_time.isoformat(),
                "timezone": entry.timezone,
            }
            if reminder and entry.start_time is not None
            else None
        )
        await self.reminders.replace_pending(
            context,
            source_type=ReminderSourceType.calendar_entry,
            source_id=entry.id,
            scheduled_for=scheduled_for,
            payload=payload,
        )

    async def _sync_task_reminder(
        self,
        context: UserContext,
        task: TaskItem,
    ) -> None:
        active = (
            task.reminder is not None and task.due_at is not None and task.status is TaskStatus.open
        )
        scheduled_for = (
            task.due_at - task.reminder.as_timedelta()
            if active and task.due_at is not None and task.reminder is not None
            else None
        )
        payload: dict[str, object] | None = (
            {
                "title": task.title,
                "source_type": ReminderSourceType.task_item.value,
                "source_id": str(task.id),
                "occurs_at": task.due_at.isoformat(),
                "timezone": task.timezone,
            }
            if active and task.due_at is not None
            else None
        )
        await self.reminders.replace_pending(
            context,
            source_type=ReminderSourceType.task_item,
            source_id=task.id,
            scheduled_for=scheduled_for,
            payload=payload,
        )

    async def create_calendar_entry(
        self,
        context: UserContext,
        data: CalendarEntryCreate,
    ) -> CalendarEntry:
        entry = await self.calendar_entries.create(context, data)
        await self._sync_calendar_reminder(context, entry)
        return entry

    async def search_calendar_entries(
        self,
        context: UserContext,
        *,
        start_time: datetime,
        end_time: datetime,
        title_query: str | None = None,
        limit: int = 50,
    ) -> Sequence[CalendarEntry]:
        local_zone = ZoneInfo(context.timezone)
        local_end = end_time.astimezone(local_zone)
        return await self.calendar_entries.search_active(
            context,
            start_time=start_time,
            end_time=end_time,
            start_date=start_time.astimezone(local_zone).date(),
            end_date=(
                local_end.date()
                if local_end.timetz().replace(tzinfo=None) == time.min
                else local_end.date() + timedelta(days=1)
            ),
            title_query=title_query,
            limit=limit,
        )

    async def get_calendar_entry(
        self,
        context: UserContext,
        entry_id: UUID,
    ) -> CalendarEntry | None:
        return await self.calendar_entries.get(context, entry_id)

    async def get_calendar_entry_for_update(
        self,
        context: UserContext,
        entry_id: UUID,
    ) -> CalendarEntry | None:
        return await self.calendar_entries.get_for_update(context, entry_id)

    async def get_calendar_entry_including_cancelled(
        self,
        context: UserContext,
        entry_id: UUID,
    ) -> CalendarEntry | None:
        return await self.calendar_entries.get_including_cancelled(context, entry_id)

    async def get_calendar_entry_updated_by_operation(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str,
    ) -> CalendarEntry | None:
        return await self.calendar_entries.get_by_updated_operation(context, run_id, operation_key)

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
            await self._sync_calendar_reminder(context, entry)
        return entry

    async def get_calendar_entry_cancelled_by_operation(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str,
    ) -> CalendarEntry | None:
        return await self.calendar_entries.get_by_cancelled_operation(
            context,
            run_id,
            operation_key,
        )

    async def cancel_calendar_entry(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        expected_row_version: int,
        cancelled_by_run_id: UUID,
        operation_key: str,
        cancellation_reason: str | None,
    ) -> CalendarEntry | None:
        entry = await self.calendar_entries.cancel(
            context,
            entry_id=entry_id,
            expected_row_version=expected_row_version,
            cancelled_by_run_id=cancelled_by_run_id,
            operation_key=operation_key,
            cancellation_reason=cancellation_reason,
        )
        if entry is not None:
            await self._sync_calendar_reminder(context, entry)
        return entry

    async def get_calendar_entry_created_by_run(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str | None = None,
    ) -> CalendarEntry | None:
        return await self.calendar_entries.get_by_created_run(context, run_id, operation_key)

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
        await self._sync_calendar_reminder(context, entry)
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
        await self._sync_calendar_reminder(context, entry)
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
        await self._sync_calendar_reminder(context, entry)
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
        await self._sync_calendar_reminder(context, entry)
        return entry

    async def _require_calendar_entry(self, context: UserContext, entry_id: UUID) -> CalendarEntry:
        entry = await self.get_calendar_entry(context, entry_id)
        if entry is None:
            raise CalendarEntryNotFoundError("Calendar entry not found")
        return entry

    async def list_calendar_conflicts(
        self,
        context: UserContext,
        *,
        start_time: datetime,
        end_time: datetime,
        default_duration: timedelta,
        exclude_entry_id: UUID | None = None,
    ) -> Sequence[CalendarEntry]:
        return await self.calendar_entries.list_overlapping(
            context,
            start_time=start_time,
            end_time=end_time,
            default_duration=default_duration,
            exclude_entry_id=exclude_entry_id,
        )

    async def create_task_item(
        self,
        context: UserContext,
        data: TaskItemCreate,
    ) -> TaskItem:
        task = await self.task_items.create(context, data)
        await self._sync_task_reminder(context, task)
        return task

    async def search_task_items(
        self,
        context: UserContext,
        *,
        title_query: str | None = None,
        limit: int = 50,
        status: TaskStatus | None = TaskStatus.open,
    ) -> Sequence[TaskItem]:
        return await self.task_items.search(
            context,
            title_query=title_query,
            limit=limit,
            status=status,
        )

    async def get_task_item(self, context: UserContext, task_id: UUID) -> TaskItem | None:
        return await self.task_items.get(context, task_id)

    async def get_task_item_updated_by_operation(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str,
    ) -> TaskItem | None:
        return await self.task_items.get_by_updated_operation(context, run_id, operation_key)

    async def update_task_item(
        self,
        context: UserContext,
        *,
        task_id: UUID,
        data: TaskItemUpdate,
        expected_row_version: int,
    ) -> TaskItem | None:
        task = await self.task_items.update(
            context,
            task_id=task_id,
            data=data,
            expected_row_version=expected_row_version,
        )
        if task is not None:
            await self._sync_task_reminder(context, task)
        return task

    async def get_task_item_created_by_run(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str | None = None,
    ) -> TaskItem | None:
        return await self.task_items.get_by_created_run(context, run_id, operation_key)

    async def set_task_status_from_ui(
        self,
        context: UserContext,
        *,
        task_id: UUID,
        status: TaskStatus,
        expected_row_version: int,
    ) -> TaskItem:
        current = await self._require_task_item(context, task_id)
        if current.status == status:
            return current
        if status == TaskStatus.open and current.status != TaskStatus.completed:
            raise ScheduleItemConflictError("Only completed task items can be reopened")
        task = await self.task_items.set_status_from_ui(
            context,
            task_id=task_id,
            status=status,
            expected_row_version=expected_row_version,
        )
        if task is None:
            raise ScheduleItemConflictError("Task item changed before this operation")
        await self._sync_task_reminder(context, task)
        return task

    async def update_task_item_from_ui(
        self,
        context: UserContext,
        *,
        task_id: UUID,
        title: str,
        due_at: datetime | None,
        expected_row_version: int,
    ) -> TaskItem:
        await self._require_task_item(context, task_id)
        task = await self.task_items.update_from_ui(
            context,
            task_id=task_id,
            title=title,
            due_at=due_at,
            expected_row_version=expected_row_version,
        )
        if task is None:
            raise ScheduleItemConflictError("Task item changed before this operation")
        await self._sync_task_reminder(context, task)
        return task

    async def _require_task_item(self, context: UserContext, task_id: UUID) -> TaskItem:
        task = await self.get_task_item(context, task_id)
        if task is None:
            raise TaskItemNotFoundError("Task item not found")
        return task
