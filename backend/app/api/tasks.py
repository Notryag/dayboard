from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.dependencies.auth import get_user_context
from app.dependencies.scheduling import TaskDep
from app.dependencies.session import commit_on_success
from app.domain.identity import UserContext
from app.domain.tasks import TaskStatus
from app.schemas.scheduling import ScheduleMutationRequest, SchedulePage
from app.schemas.tasks import TaskItemUpdateRequest, TaskItemView

router = APIRouter(prefix="/api/task-items")


@router.get("", response_model=SchedulePage[TaskItemView])
async def list_task_items(
    service: TaskDep,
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


@router.post("/{task_id}/complete", response_model=TaskItemView, dependencies=[commit_on_success])
async def complete_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    service: TaskDep,
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    task = await service.set_task_status_from_ui(
        user_context,
        task_id=task_id,
        status=TaskStatus.completed,
        expected_row_version=body.expected_row_version,
    )
    return TaskItemView.from_domain(task)


@router.post("/{task_id}/reopen", response_model=TaskItemView, dependencies=[commit_on_success])
async def reopen_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    service: TaskDep,
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    task = await service.set_task_status_from_ui(
        user_context,
        task_id=task_id,
        status=TaskStatus.open,
        expected_row_version=body.expected_row_version,
    )
    return TaskItemView.from_domain(task)


@router.put("/{task_id}", response_model=TaskItemView, dependencies=[commit_on_success])
async def update_task_item_from_ui(
    task_id: UUID,
    body: TaskItemUpdateRequest,
    service: TaskDep,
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


@router.post("/{task_id}/cancel", response_model=TaskItemView, dependencies=[commit_on_success])
async def cancel_task_item_from_ui(
    task_id: UUID,
    body: ScheduleMutationRequest,
    service: TaskDep,
    user_context: UserContext = Depends(get_user_context),
) -> TaskItemView:
    task = await service.set_task_status_from_ui(
        user_context,
        task_id=task_id,
        status=TaskStatus.cancelled,
        expected_row_version=body.expected_row_version,
    )
    return TaskItemView.from_domain(task)
