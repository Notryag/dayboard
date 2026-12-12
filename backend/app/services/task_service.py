from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from app.domain.errors import ScheduleItemConflictError
from app.domain.identity import UserContext
from app.domain.tasks import TaskItem, TaskItemCreate, TaskItemUpdate, TaskStatus
from app.repositories.reminder_repository import ReminderDeliveryRepository
from app.repositories.task_repository import TaskItemRepository
from app.schemas.scheduling import SchedulePage
from app.schemas.tasks import (
    CreateTaskItemInput,
    SearchTaskItemsInput,
    TaskItemToolResult,
    TaskItemView,
    UpdateTaskItemInput,
)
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


class TaskItemNotFoundError(LookupError):
    pass


class TaskItemChangedError(RuntimeError):
    pass


@dataclass(kw_only=True)
class TaskService:
    task_items: TaskItemRepository
    reminders: ReminderDeliveryRepository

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
        if selected_date is not None and (due_from is not None or due_to is not None):
            raise InvalidScheduleRange("date cannot be combined with due_from or due_to")
        if selected_date is not None and due_kind == "undated":
            raise InvalidScheduleRange("date cannot be combined with due_kind=undated")
        if due_kind == "undated" and (due_from is not None or due_to is not None):
            raise InvalidScheduleRange(
                "due_kind=undated cannot be combined with due_from or due_to"
            )
        if selected_date is not None:
            due_from, due_to = resolve_local_date_window(
                selected_date, selected_date, context.timezone
            )
            due_kind = "dated"
        validate_aware_range(due_from, due_to, "due_from", "due_to")
        cursor_due = None
        cursor_created = None
        cursor_id = None
        cursor_has_due = None
        if cursor:
            payload = decode_cursor(cursor, "task")
            try:
                cursor_has_due = payload["has_due_at"]
                if not isinstance(cursor_has_due, bool):
                    raise InvalidScheduleCursor("Invalid pagination cursor")
                cursor_due = cursor_datetime(payload["due_at"]) if cursor_has_due else None
                cursor_created = cursor_datetime(payload["created_at"])
                cursor_id = UUID(payload["id"])
            except (KeyError, TypeError, ValueError, InvalidScheduleCursor) as exc:
                raise InvalidScheduleCursor("Invalid pagination cursor") from exc
        tasks = await self.task_items.list_page(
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
            next_cursor = encode_cursor(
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

    async def create_task_item(
        self,
        context: UserContext,
        data: TaskItemCreate,
    ) -> TaskItem:
        task = await self.task_items.create(context, data)
        await sync_reminder(self.reminders, context, task)
        return task

    async def create_task_item_from_agent(
        self,
        context: UserContext,
        data: CreateTaskItemInput,
        *,
        created_by_run_id: UUID | None = None,
        operation_key: str | None = None,
    ) -> TaskItemToolResult:
        if created_by_run_id is not None:
            existing = await self.task_items.get_by_created_run(
                context, created_by_run_id, operation_key
            )
            if existing is not None:
                return TaskItemToolResult(type="task_item_created", task_item=existing)
        task = await self.create_task_item(
            context,
            TaskItemCreate(
                **data.model_dump(),
                created_by_run_id=created_by_run_id,
                created_operation_key=operation_key,
            ),
        )
        return TaskItemToolResult(type="task_item_created", task_item=task)

    async def search_task_items(
        self,
        context: UserContext,
        data: SearchTaskItemsInput,
        *,
        limit: int = 50,
    ) -> list[TaskItem]:
        return await self.task_items.search(
            context,
            title_query=data.title_query,
            limit=limit,
            status=data.status,
        )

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
            await sync_reminder(self.reminders, context, task)
        return task

    async def update_task_item_from_agent(
        self,
        context: UserContext,
        data: UpdateTaskItemInput,
        *,
        updated_by_run_id: UUID,
        operation_key: str,
    ) -> TaskItemToolResult:
        repeated = await self.task_items.get_by_updated_operation(
            context, updated_by_run_id, operation_key
        )
        if repeated is not None:
            return TaskItemToolResult(type="task_item_updated", task_item=repeated)

        existing = await self._require_task_item(context, data.task_item_id)
        updated = await self.update_task_item(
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
        return TaskItemToolResult(type="task_item_updated", task_item=updated)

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
        await sync_reminder(self.reminders, context, task)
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
        await sync_reminder(self.reminders, context, task)
        return task

    async def _require_task_item(self, context: UserContext, task_id: UUID) -> TaskItem:
        task = await self.task_items.get(context, task_id)
        if task is None:
            raise TaskItemNotFoundError("Task item not found")
        return task
