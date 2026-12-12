from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.domain.calendar import Reminder
from app.domain.tasks import TaskItem, TaskStatus
from app.schemas.scheduling import ScheduleMutationRequest


class TaskItemUpdateRequest(ScheduleMutationRequest):
    title: str = Field(min_length=1, max_length=240)
    due_at: AwareDatetime | None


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


class CreateTaskItemInput(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    due_at: AwareDatetime | None = None
    timezone: str = Field(min_length=1, max_length=64)
    reminder: Reminder | None = None


class TaskItemToolResult(BaseModel):
    type: Literal["task_item_created", "task_item_updated"]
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
