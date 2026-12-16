from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.domain.conversations import ConversationRole
from app.schemas.calendar import CalendarEntryView
from app.schemas.tasks import TaskItemView


class ThreadCreateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)


DAYBOARD_PRESENTATION_KIND = "dayboard.schedule-results"
DAYBOARD_PRESENTATION_SCHEMA_VERSION = 1

ScheduleOperation = Literal[
    "calendar_entry_created",
    "calendar_entry_found",
    "calendar_entry_rescheduled",
    "calendar_entry_cancelled",
    "task_item_created",
    "task_item_found",
    "task_item_updated",
]


class CalendarPresentationItem(BaseModel):
    kind: Literal["calendar"] = "calendar"
    value: CalendarEntryView


class TaskPresentationItem(BaseModel):
    kind: Literal["task"] = "task"
    value: TaskItemView


SchedulePresentationItem = Annotated[
    CalendarPresentationItem | TaskPresentationItem,
    Field(discriminator="kind"),
]


class ScheduleResultPart(BaseModel):
    tool_call_id: str = Field(min_length=1, max_length=240)
    operation: ScheduleOperation
    item: SchedulePresentationItem

    @model_validator(mode="after")
    def validate_operation_kind(self) -> ScheduleResultPart:
        expected_prefix = "calendar_entry_" if self.item.kind == "calendar" else "task_item_"
        if not self.operation.startswith(expected_prefix):
            raise ValueError("schedule operation does not match its item kind")
        return self


class DayboardPresentationPayload(BaseModel):
    parts: list[ScheduleResultPart] = Field(max_length=100)
    suggestions: list[Annotated[str, Field(min_length=1, max_length=240)]] | None = Field(
        default=None, max_length=10, exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def require_unique_entities(self) -> DayboardPresentationPayload:
        entity_keys = [(part.item.kind, part.item.value.id) for part in self.parts]
        if len(entity_keys) != len(set(entity_keys)):
            raise ValueError("presentation cannot contain duplicate schedule entities")
        return self


class DayboardPresentationEnvelope(BaseModel):
    kind: Literal["dayboard.schedule-results"] = DAYBOARD_PRESENTATION_KIND
    schema_version: Literal[1] = DAYBOARD_PRESENTATION_SCHEMA_VERSION
    payload: DayboardPresentationPayload


class DayboardConversationMessage(BaseModel):
    id: UUID
    thread_id: UUID
    run_id: UUID
    role: ConversationRole
    content: str
    presentation: DayboardPresentationEnvelope | None
    created_at: AwareDatetime


class DayboardConversationMessagePage(BaseModel):
    items: list[DayboardConversationMessage]
    next_cursor: UUID | None


class PrimaryConversationPage(DayboardConversationMessagePage):
    active_run_id: UUID | None
