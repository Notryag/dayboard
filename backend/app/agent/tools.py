from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.clarification_candidates import RunClarificationCandidates
from app.contracts.run_unit_of_work import RunUnitOfWork
from app.dependencies.scheduling import build_calendar_service, build_task_service
from app.domain.calendar import Reminder
from app.domain.identity import UserContext
from app.domain.runs import AgentRunStatus
from app.domain.tasks import TaskStatus
from app.schemas.calendar import (
    CalendarEntryRescheduleResult,
    CalendarEntryToolResult,
    CalendarEntryView,
    CancelCalendarEntryInput,
    CreateCalendarEntryInput,
    RescheduleCalendarEntryInput,
    SearchCalendarEntriesInput,
)
from app.schemas.conversations import ScheduleResultPart
from app.schemas.tasks import (
    CreateTaskItemInput,
    SearchTaskItemsInput,
    TaskItemToolResult,
    TaskItemView,
    UpdateTaskItemInput,
)
from app.services.run_receipts import ScheduleReceipt, load_run_receipts, save_run_receipt
from app.timezones import resolve_local_datetime

LocalMinute = Annotated[
    str,
    Field(
        pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$",
        description="Beijing Time local datetime in YYYY-MM-DDTHH:mm format, without an offset.",
    ),
]


def _parse_local_minute(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M")


class AgentCreateCalendarEntryInput(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    local_date: date | None = Field(
        default=None, description="Local date for an anytime entry with no clock time."
    )
    local_start: LocalMinute | None = Field(
        default=None,
    )
    local_end: LocalMinute | None = Field(
        default=None,
    )
    anchor_entry_id: UUID | None = Field(
        default=None,
        description="Existing timed calendar entry whose end anchors this new entry.",
    )
    expected_anchor_row_version: int | None = Field(
        default=None,
        ge=1,
        description="The anchor's row_version returned by search_calendar_entries.",
    )
    participants: list[str] = Field(default_factory=list)
    reminder: Reminder | None = Field(
        default_factory=lambda: Reminder(offset="PT0M", anchor="start_time"),
        description=(
            "Defaults to PT0M at start; use an explicit advance offset or null for no reminder."
        ),
    )

    @model_validator(mode="after")
    def validate_timing(self) -> AgentCreateCalendarEntryInput:
        anchor_mode = self.anchor_entry_id is not None
        if anchor_mode != (self.expected_anchor_row_version is not None):
            raise ValueError(
                "anchor_entry_id and expected_anchor_row_version must be provided together"
            )
        if (
            sum(
                value is not None
                for value in (self.local_date, self.local_start, self.anchor_entry_id)
            )
            != 1
        ):
            raise ValueError("provide exactly one of local_date, local_start, or anchor_entry_id")
        if self.local_date is not None and self.local_end is not None:
            raise ValueError("local_end requires local_start")
        if anchor_mode and self.local_end is not None:
            raise ValueError("anchor-based entries cannot provide local_end")
        return self


class AgentCreateTaskItemInput(BaseModel):
    title: str = Field(min_length=1, max_length=240)


class AgentSearchCalendarEntriesInput(BaseModel):
    local_start: LocalMinute | None = Field(
        default=None,
    )
    local_end: LocalMinute | None = Field(
        default=None,
    )
    title_query: str | None = Field(default=None, min_length=1, max_length=240)

    @model_validator(mode="after")
    def validate_date_window(self) -> AgentSearchCalendarEntriesInput:
        if (self.local_start is None) != (self.local_end is None):
            raise ValueError("local_start and local_end must be provided together")
        if (
            self.local_start is not None
            and self.local_end is not None
            and self.local_start >= self.local_end
        ):
            raise ValueError("local_start must be before local_end")
        return self


class AgentRescheduleCalendarEntryInput(BaseModel):
    calendar_entry_id: UUID
    new_date: date | None = None
    new_local_start: LocalMinute | None = None
    new_local_end: LocalMinute | None = None
    new_duration_minutes: int | None = Field(default=None, ge=1, le=10080)
    expected_row_version: int = Field(ge=1)

    @model_validator(mode="after")
    def validate_target(self) -> AgentRescheduleCalendarEntryInput:
        if self.new_date is not None and self.new_local_start is not None:
            raise ValueError("new_date and new_local_start cannot be combined")
        if self.new_local_end is not None and self.new_duration_minutes is not None:
            raise ValueError("new_local_end and new_duration_minutes cannot be combined")
        if (
            self.new_date is None
            and self.new_local_start is None
            and self.new_local_end is None
            and self.new_duration_minutes is None
        ):
            raise ValueError("provide at least one calendar time change")
        return self


class AgentUpdateTaskItemInput(BaseModel):
    task_item_id: UUID
    expected_row_version: int = Field(ge=1)
    new_title: str | None = Field(default=None, min_length=1, max_length=240)
    new_status: TaskStatus | None = None

    @model_validator(mode="after")
    def validate_change(self) -> AgentUpdateTaskItemInput:
        if self.new_title is None and self.new_status is None:
            raise ValueError("provide at least one task change")
        return self


def _calendar_entry_view(entry) -> dict[str, Any]:
    return CalendarEntryView.from_domain(entry).model_dump(mode="json")


def _task_item_view(task) -> dict[str, Any]:
    return TaskItemView.from_domain(task).model_dump(mode="json")


def _calendar_entry_receipt(entry) -> dict[str, Any]:
    receipt = {
        "id": str(entry.id),
        "title": entry.title,
        "timing_kind": entry.timing_kind.value,
        "status": (
            "cancelled"
            if entry.cancelled_at is not None
            else "completed"
            if entry.completed_at is not None
            else "scheduled"
        ),
        "row_version": entry.row_version,
    }
    if entry.scheduled_date is not None:
        receipt["scheduled_date"] = entry.scheduled_date.isoformat()
    if entry.start_time is not None:
        receipt["local_start"] = (
            entry.start_time.astimezone(ZoneInfo(entry.timezone))
            .replace(tzinfo=None)
            .isoformat(timespec="minutes")
        )
    if entry.end_time is not None:
        receipt["local_end"] = (
            entry.end_time.astimezone(ZoneInfo(entry.timezone))
            .replace(tzinfo=None)
            .isoformat(timespec="minutes")
        )
    if entry.reminder is not None:
        receipt["reminder"] = entry.reminder.model_dump()
    return receipt


def _task_item_receipt(task) -> dict[str, Any]:
    receipt = {
        "id": str(task.id),
        "title": task.title,
        "status": task.status.value,
        "row_version": task.row_version,
    }
    if task.due_at is not None:
        receipt["local_due"] = (
            task.due_at.astimezone(ZoneInfo(task.timezone))
            .replace(tzinfo=None)
            .isoformat(timespec="minutes")
        )
    if task.reminder is not None:
        receipt["reminder"] = task.reminder.model_dump()
    return receipt


def _schedule_item_artifact(operation: str, kind: str, value: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "schedule_item_result",
        "operation": operation,
        "item": {"kind": kind, "value": value},
    }


def _calendar_write_result(result: CalendarEntryToolResult | CalendarEntryRescheduleResult):
    content = {
        "type": result.type,
        "calendar_entry": _calendar_entry_receipt(result.calendar_entry),
        "conflicts": [_calendar_entry_receipt(entry) for entry in result.conflicts],
    }
    artifact = _schedule_item_artifact(
        result.type,
        "calendar",
        _calendar_entry_view(result.calendar_entry),
    )
    return content, artifact


def _task_write_result(result: TaskItemToolResult):
    content = {
        "type": result.type,
        "task_item": _task_item_receipt(result.task_item),
    }
    artifact = _schedule_item_artifact(
        result.type,
        "task",
        _task_item_view(result.task_item),
    )
    return content, artifact


def _schedule_items_artifact(
    operation: str,
    kind: str,
    values: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "type": "schedule_items_result",
        "operation": operation,
        "items": [{"kind": kind, "value": value} for value in values],
    }


def _create_operation_key(kind: str, data: BaseModel) -> str:
    identity = f"{kind}:{data.model_dump_json()}"
    return sha256(identity.encode("utf-8")).hexdigest()


def build_scheduling_tools(
    *,
    session: AsyncSession,
    context: UserContext,
    run_id: UUID | None,
    session_lock: asyncio.Lock | None = None,
    clarification_candidates: RunClarificationCandidates | None = None,
    run_unit_of_work: RunUnitOfWork | None = None,
) -> list[StructuredTool]:
    """Build agent-safe scheduling tools with trusted context injected.

    The model only sees product fields. Database session and trusted user context,
    and run identity stay server-owned and are captured by these closures.
    """
    tool_lock = session_lock or asyncio.Lock()
    calendar_service = build_calendar_service(session)
    task_service = build_task_service(session)

    def scheduling_tool(
        name: str,
        handler,
        schema: type[BaseModel],
        description: str,
        *,
        write: bool,
    ) -> StructuredTool:
        async def serialized(**kwargs):
            async with tool_lock:
                try:
                    input_data = schema.model_validate(kwargs)
                    run = None
                    receipt_key = None
                    if write and run_unit_of_work is not None:
                        if run_id is None:
                            raise RuntimeError("Durable scheduling writes require a Run")
                        run = await run_unit_of_work.runs.get_for_update(context, run_id)
                        if run is None or run.status != AgentRunStatus.running:
                            raise asyncio.CancelledError()
                        # Keep the key prefix used by previously committed receipts.
                        receipt_key = _create_operation_key(f"agent_{name}", input_data)
                        receipts = await load_run_receipts(run_unit_of_work.events, context, run_id)
                        for receipt in receipts:
                            if receipt.operation_key == receipt_key:
                                await session.commit()
                                part = receipt.part
                                return receipt.content, {
                                    "type": "schedule_item_result",
                                    "operation": part.operation,
                                    "item": part.item.model_dump(mode="json"),
                                }
                    result = await handler(input_data)
                    if run is not None and run_unit_of_work is not None and receipt_key is not None:
                        content, artifact = result
                        receipt = ScheduleReceipt(
                            operation_key=receipt_key,
                            content=content,
                            part=ScheduleResultPart.model_validate(
                                {
                                    "tool_call_id": f"receipt:{receipt_key}",
                                    "operation": artifact["operation"],
                                    "item": artifact["item"],
                                }
                            ),
                        )
                        await save_run_receipt(run_unit_of_work, context, run, receipt)
                    await session.commit()
                    return result
                except BaseException:
                    await session.rollback()
                    raise

        return StructuredTool.from_function(
            coroutine=serialized,
            name=name,
            description=description,
            args_schema=schema,
            response_format="content_and_artifact",
        )

    async def agent_create_calendar_entry(input_data: AgentCreateCalendarEntryInput):
        data = CreateCalendarEntryInput(
            title=input_data.title,
            scheduled_date=input_data.local_date,
            start_time=(
                resolve_local_datetime(
                    _parse_local_minute(input_data.local_start), context.timezone
                )
                if input_data.local_start
                else None
            ),
            end_time=(
                resolve_local_datetime(_parse_local_minute(input_data.local_end), context.timezone)
                if input_data.local_end
                else None
            ),
            timezone=context.timezone,
            participants=input_data.participants,
            reminder=(
                input_data.reminder
                if input_data.local_start or input_data.anchor_entry_id
                else None
            ),
            anchor_entry_id=input_data.anchor_entry_id,
            expected_anchor_row_version=input_data.expected_anchor_row_version,
        )
        result = await calendar_service.create_calendar_entry_from_agent(
            context,
            data,
            created_by_run_id=run_id,
            operation_key=_create_operation_key("calendar_entry", input_data),
        )
        return _calendar_write_result(result)

    async def agent_search_calendar_entries(input_data: AgentSearchCalendarEntriesInput):
        if input_data.local_start is None:
            local_today = datetime.now(ZoneInfo(context.timezone)).date()
            local_start = datetime.combine(local_today, time.min)
            local_end = local_start + timedelta(days=90)
        else:
            local_start = _parse_local_minute(input_data.local_start)
            assert input_data.local_end is not None
            local_end = _parse_local_minute(input_data.local_end)
        start_time = resolve_local_datetime(local_start, context.timezone)
        end_time = resolve_local_datetime(local_end, context.timezone)
        entries = await calendar_service.search_calendar_entries(
            context,
            SearchCalendarEntriesInput(
                start_time=start_time,
                end_time=end_time,
                title_query=input_data.title_query,
            ),
            limit=51,
        )
        has_more = len(entries) > 50
        entries = entries[:50]
        content = {
            "items": [_calendar_entry_receipt(entry) for entry in entries],
            "has_more": has_more,
            "query": {
                "local_start": local_start.isoformat(timespec="minutes"),
                "local_end": local_end.isoformat(timespec="minutes"),
                "title_query": input_data.title_query,
            },
        }
        snapshots = [_calendar_entry_view(entry) for entry in entries]
        artifact = _schedule_items_artifact(
            "calendar_entry_found",
            "calendar",
            snapshots,
        )
        if clarification_candidates is not None:
            content["candidate_set_key"] = clarification_candidates.register(
                snapshots, has_more=has_more, kind="calendar"
            )
        return content, artifact

    async def agent_reschedule_calendar_entry(input_data: AgentRescheduleCalendarEntryInput):
        if run_id is None:
            raise RuntimeError("Rescheduling requires a run id")
        data = RescheduleCalendarEntryInput(
            calendar_entry_id=input_data.calendar_entry_id,
            new_date=input_data.new_date,
            new_start_time=(
                resolve_local_datetime(
                    _parse_local_minute(input_data.new_local_start), context.timezone
                )
                if input_data.new_local_start
                else None
            ),
            new_end_time=(
                resolve_local_datetime(
                    _parse_local_minute(input_data.new_local_end), context.timezone
                )
                if input_data.new_local_end
                else None
            ),
            new_duration_minutes=input_data.new_duration_minutes,
            expected_row_version=input_data.expected_row_version,
        )
        result = await calendar_service.reschedule_calendar_entry_from_agent(
            context,
            data,
            updated_by_run_id=run_id,
            operation_key=_create_operation_key("calendar_entry_reschedule", input_data),
        )
        return _calendar_write_result(result)

    async def agent_cancel_calendar_entry(input_data: CancelCalendarEntryInput):
        if run_id is None:
            raise RuntimeError("Cancelling requires a run id")
        result = await calendar_service.cancel_calendar_entry_from_agent(
            context,
            input_data,
            cancelled_by_run_id=run_id,
            operation_key=_create_operation_key("calendar_entry_cancel", input_data),
        )
        content = {
            "type": result.type,
            "calendar_entry": _calendar_entry_receipt(result.calendar_entry),
        }
        artifact = _schedule_item_artifact(
            result.type,
            "calendar",
            _calendar_entry_view(result.calendar_entry),
        )
        return content, artifact

    async def agent_create_task_item(input_data: AgentCreateTaskItemInput):
        data = CreateTaskItemInput(
            title=input_data.title,
            timezone=context.timezone,
        )
        result = await task_service.create_task_item_from_agent(
            context,
            data,
            created_by_run_id=run_id,
            operation_key=_create_operation_key("task_item", input_data),
        )
        return _task_write_result(result)

    async def agent_search_task_items(input_data: SearchTaskItemsInput):
        tasks = await task_service.search_task_items(context, input_data, limit=51)
        has_more = len(tasks) > 50
        tasks = tasks[:50]
        content = {
            "items": [_task_item_receipt(task) for task in tasks],
            "has_more": has_more,
            "query": input_data.model_dump(mode="json"),
        }
        snapshots = [_task_item_view(task) for task in tasks]
        artifact = _schedule_items_artifact(
            "task_item_found",
            "task",
            snapshots,
        )
        if clarification_candidates is not None:
            content["candidate_set_key"] = clarification_candidates.register(
                snapshots, has_more=has_more, kind="task"
            )
        return content, artifact

    async def agent_update_task_item(input_data: AgentUpdateTaskItemInput):
        if run_id is None:
            raise RuntimeError("Updating a task requires a run id")
        data = UpdateTaskItemInput(
            task_item_id=input_data.task_item_id,
            expected_row_version=input_data.expected_row_version,
            new_title=input_data.new_title,
            new_status=input_data.new_status,
        )
        result = await task_service.update_task_item_from_agent(
            context,
            data,
            updated_by_run_id=run_id,
            operation_key=_create_operation_key("task_item_update", input_data),
        )
        return _task_write_result(result)

    return [
        scheduling_tool(
            "create_calendar_entry",
            agent_create_calendar_entry,
            AgentCreateCalendarEntryInput,
            "Create a calendar entry on a concrete local date, with or without a clock time.",
            write=True,
        ),
        scheduling_tool(
            "search_calendar_entries",
            agent_search_calendar_entries,
            AgentSearchCalendarEntriesInput,
            "List or search calendar entries overlapping an optional local interval.",
            write=False,
        ),
        scheduling_tool(
            "reschedule_calendar_entry",
            agent_reschedule_calendar_entry,
            AgentRescheduleCalendarEntryInput,
            "Change one identified calendar entry's local date, start, and/or end time.",
            write=True,
        ),
        scheduling_tool(
            "cancel_calendar_entry",
            agent_cancel_calendar_entry,
            CancelCalendarEntryInput,
            "Cancel one identified calendar entry.",
            write=True,
        ),
        scheduling_tool(
            "create_task_item",
            agent_create_task_item,
            AgentCreateTaskItemInput,
            "Create an action with no resolvable date or time.",
            write=True,
        ),
        scheduling_tool(
            "search_task_items",
            agent_search_task_items,
            SearchTaskItemsInput,
            "Search tasks by title and status before changing one.",
            write=False,
        ),
        scheduling_tool(
            "update_task_item",
            agent_update_task_item,
            AgentUpdateTaskItemInput,
            "Update one identified task's title or status.",
            write=True,
        ),
    ]
