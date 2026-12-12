from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.domain.calendar import CalendarEntry, CalendarTimingKind, Reminder
from app.schemas.scheduling import ScheduleMutationRequest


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


class CancelCalendarEntryInput(BaseModel):
    calendar_entry_id: UUID
    expected_row_version: int = Field(ge=1)
    reason: str | None = Field(default=None, max_length=500)


class CalendarEntryCancellationResult(BaseModel):
    type: str = "calendar_entry_cancelled"
    calendar_entry: CalendarEntry
    summary: str
