from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.calendar import Reminder
from app.domain.identity import UserContext
from app.domain.tasks import TaskItem, TaskItemCreate, TaskItemUpdate, TaskStatus
from app.models.tasks import TaskItemRow


class TaskItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, context: UserContext, data: TaskItemCreate) -> TaskItem:
        row = TaskItemRow(
            user_id=context.user_id,
            title=data.title,
            due_at=data.due_at,
            timezone=data.timezone,
            reminder=data.reminder.model_dump() if data.reminder else None,
            status=data.status.value,
            created_by_run_id=data.created_by_run_id,
            created_operation_key=data.created_operation_key,
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return _from_row(row)

    async def list_page(
        self,
        context: UserContext,
        *,
        status: TaskStatus | None,
        due_kind: Literal["all", "dated", "undated"],
        due_from: datetime | None,
        due_to: datetime | None,
        cursor_due_at: datetime | None,
        cursor_created_at: datetime | None,
        cursor_id: UUID | None,
        cursor_has_due_at: bool | None,
        limit: int,
    ) -> list[TaskItem]:
        conditions = [
            TaskItemRow.user_id == context.user_id,
            TaskItemRow.deleted_at.is_(None),
        ]
        if status is not None:
            conditions.append(TaskItemRow.status == status.value)
        if due_kind == "dated":
            conditions.append(TaskItemRow.due_at.is_not(None))
        elif due_kind == "undated":
            conditions.append(TaskItemRow.due_at.is_(None))
        if due_from is not None:
            conditions.append(TaskItemRow.due_at >= due_from)
        if due_to is not None:
            conditions.append(TaskItemRow.due_at < due_to)
        if cursor_created_at is not None and cursor_id is not None:
            trailing_order = or_(
                TaskItemRow.created_at < cursor_created_at,
                and_(TaskItemRow.created_at == cursor_created_at, TaskItemRow.id < cursor_id),
            )
            if cursor_has_due_at and cursor_due_at is not None:
                conditions.append(
                    or_(
                        TaskItemRow.due_at > cursor_due_at,
                        and_(TaskItemRow.due_at == cursor_due_at, trailing_order),
                        TaskItemRow.due_at.is_(None),
                    )
                )
            else:
                conditions.extend([TaskItemRow.due_at.is_(None), trailing_order])
        result = await self.session.scalars(
            select(TaskItemRow)
            .where(*conditions)
            .order_by(
                TaskItemRow.due_at.asc().nulls_last(),
                TaskItemRow.created_at.desc(),
                TaskItemRow.id.desc(),
            )
            .limit(limit)
        )
        return [_from_row(row) for row in result]

    async def search(
        self,
        context: UserContext,
        *,
        title_query: str | None = None,
        limit: int = 50,
        status: TaskStatus | None = TaskStatus.open,
    ) -> list[TaskItem]:
        conditions = [
            TaskItemRow.user_id == context.user_id,
            TaskItemRow.deleted_at.is_(None),
        ]
        if title_query:
            conditions.append(TaskItemRow.title.ilike(f"%{title_query}%"))
        if status is not None:
            conditions.append(TaskItemRow.status == status.value)
        result = await self.session.scalars(
            select(TaskItemRow)
            .where(*conditions)
            .order_by(
                TaskItemRow.due_at.asc().nulls_last(),
                TaskItemRow.created_at.desc(),
                TaskItemRow.id.asc(),
            )
            .limit(limit)
        )
        return [_from_row(row) for row in result]

    async def get(self, context: UserContext, task_id: UUID) -> TaskItem | None:
        row = await self.session.scalar(
            select(TaskItemRow).where(
                TaskItemRow.id == task_id,
                TaskItemRow.user_id == context.user_id,
                TaskItemRow.deleted_at.is_(None),
            )
        )
        return _from_row(row) if row else None

    async def get_by_updated_operation(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str,
    ) -> TaskItem | None:
        row = await self.session.scalar(
            select(TaskItemRow).where(
                TaskItemRow.user_id == context.user_id,
                TaskItemRow.updated_by_run_id == run_id,
                TaskItemRow.updated_operation_key == operation_key,
                TaskItemRow.deleted_at.is_(None),
            )
        )
        return _from_row(row) if row else None

    async def update(
        self,
        context: UserContext,
        *,
        task_id: UUID,
        data: TaskItemUpdate,
        expected_row_version: int,
    ) -> TaskItem | None:
        values = {
            "updated_by_run_id": data.updated_by_run_id,
            "updated_operation_key": data.updated_operation_key,
            "row_version": TaskItemRow.row_version + 1,
            "updated_at": func.now(),
        }
        if data.title is not None:
            values["title"] = data.title
        if data.due_at is not None:
            values["due_at"] = data.due_at
        if data.status is not None:
            values["status"] = data.status.value
        row = await self.session.scalar(
            update(TaskItemRow)
            .where(
                TaskItemRow.id == task_id,
                TaskItemRow.user_id == context.user_id,
                TaskItemRow.row_version == expected_row_version,
                TaskItemRow.deleted_at.is_(None),
            )
            .values(**values)
            .returning(TaskItemRow)
        )
        return _from_row(row) if row else None

    async def update_from_ui(
        self,
        context: UserContext,
        *,
        task_id: UUID,
        title: str,
        due_at: datetime | None,
        expected_row_version: int,
    ) -> TaskItem | None:
        row = await self.session.scalar(
            update(TaskItemRow)
            .where(
                TaskItemRow.id == task_id,
                TaskItemRow.user_id == context.user_id,
                TaskItemRow.row_version == expected_row_version,
                TaskItemRow.deleted_at.is_(None),
            )
            .values(
                title=title,
                due_at=due_at,
                updated_by_run_id=None,
                updated_operation_key=None,
                row_version=TaskItemRow.row_version + 1,
                updated_at=func.now(),
            )
            .returning(TaskItemRow)
        )
        return _from_row(row) if row else None

    async def get_by_created_run(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str | None = None,
    ) -> TaskItem | None:
        conditions = [
            TaskItemRow.user_id == context.user_id,
            TaskItemRow.created_by_run_id == run_id,
            TaskItemRow.deleted_at.is_(None),
        ]
        if operation_key is not None:
            conditions.append(TaskItemRow.created_operation_key == operation_key)
        row = await self.session.scalar(select(TaskItemRow).where(*conditions))
        return _from_row(row) if row else None

    async def set_status_from_ui(
        self,
        context: UserContext,
        *,
        task_id: UUID,
        status: TaskStatus,
        expected_row_version: int,
    ) -> TaskItem | None:
        row = await self.session.scalar(
            update(TaskItemRow)
            .where(
                TaskItemRow.id == task_id,
                TaskItemRow.user_id == context.user_id,
                TaskItemRow.row_version == expected_row_version,
                TaskItemRow.deleted_at.is_(None),
            )
            .values(
                status=status.value,
                updated_at=func.now(),
                updated_by_run_id=None,
                updated_operation_key=None,
                row_version=TaskItemRow.row_version + 1,
            )
            .returning(TaskItemRow)
        )
        return _from_row(row) if row else None


def _from_row(row: TaskItemRow) -> TaskItem:
    return TaskItem(
        id=row.id,
        row_version=row.row_version,
        user_id=row.user_id,
        title=row.title,
        due_at=row.due_at,
        timezone=row.timezone,
        reminder=Reminder.model_validate(row.reminder) if row.reminder else None,
        status=TaskStatus(row.status),
        created_by_run_id=row.created_by_run_id,
        created_operation_key=row.created_operation_key,
        updated_by_run_id=row.updated_by_run_id,
        updated_operation_key=row.updated_operation_key,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
