from __future__ import annotations

from datetime import date, datetime
from typing import Generic, Literal, TypeVar
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.domain.calendar import CalendarEntry, CalendarTimingKind, Reminder
from app.domain.tasks import TaskItem, TaskStatus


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
