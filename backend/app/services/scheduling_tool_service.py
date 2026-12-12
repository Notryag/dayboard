"""Serialize scheduling operations and commit durable Run receipts with their writes."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from app.contracts.run_unit_of_work import RunUnitOfWork
from app.domain.calendar import CalendarEntry
from app.domain.identity import UserContext
from app.domain.runs import AgentRunStatus
from app.domain.tasks import TaskItem
from app.schemas.calendar import SearchCalendarEntriesInput
from app.schemas.conversations import ScheduleResultPart
from app.schemas.tasks import SearchTaskItemsInput
from app.services.calendar_service import CalendarService
from app.services.run_receipts import ScheduleReceipt, load_run_receipts, save_run_receipt
from app.services.task_service import TaskService

SEARCH_LIMIT = 50
ToolResult = tuple[dict[str, Any], dict[str, Any]]


def operation_key(kind: str, data: BaseModel) -> str:
    identity = f"{kind}:{data.model_dump_json()}"
    return sha256(identity.encode("utf-8")).hexdigest()


@dataclass(kw_only=True)
class SchedulingToolService:
    context: UserContext
    run_id: UUID | None
    calendar: CalendarService
    tasks: TaskService
    lock: asyncio.Lock
    commit: Callable[[], Awaitable[None]]
    rollback: Callable[[], Awaitable[None]]
    run_unit_of_work: RunUnitOfWork | None

    def default_calendar_window(self) -> tuple[datetime, datetime]:
        today = datetime.now(ZoneInfo(self.context.timezone)).date()
        start = datetime.combine(today, time.min)
        return start, start + timedelta(days=90)

    async def search_calendar_entries(
        self, data: SearchCalendarEntriesInput
    ) -> tuple[list[CalendarEntry], bool]:
        entries = await self.calendar.search_calendar_entries(
            self.context, data, limit=SEARCH_LIMIT + 1
        )
        return entries[:SEARCH_LIMIT], len(entries) > SEARCH_LIMIT

    async def search_task_items(self, data: SearchTaskItemsInput) -> tuple[list[TaskItem], bool]:
        tasks = await self.tasks.search_task_items(self.context, data, limit=SEARCH_LIMIT + 1)
        return tasks[:SEARCH_LIMIT], len(tasks) > SEARCH_LIMIT

    async def execute(
        self,
        name: str,
        schema: type[BaseModel],
        arguments: dict[str, Any],
        handler: Callable[[Any], Awaitable[ToolResult]],
        *,
        write: bool,
    ) -> ToolResult:
        async with self.lock:
            try:
                data = schema.model_validate(arguments)
                if write and self.run_unit_of_work is not None:
                    result = await self._write_once(self.run_unit_of_work, name, data, handler)
                else:
                    result = await handler(data)
                await self.commit()
                return result
            except BaseException:
                await self.rollback()
                raise

    async def _write_once(
        self,
        unit_of_work: RunUnitOfWork,
        name: str,
        data: BaseModel,
        handler: Callable[[Any], Awaitable[ToolResult]],
    ) -> ToolResult:
        if self.run_id is None:
            raise RuntimeError("Durable scheduling writes require a Run")
        run = await unit_of_work.runs.get_for_update(self.context, self.run_id)
        if run is None or run.status != AgentRunStatus.running:
            raise asyncio.CancelledError()

        # Keep the key prefix used by previously committed receipts.
        key = operation_key(f"agent_{name}", data)
        receipts = await load_run_receipts(unit_of_work.events, self.context, self.run_id)
        for receipt in receipts:
            if receipt.operation_key == key:
                return receipt.content, {
                    "type": "schedule_item_result",
                    "operation": receipt.part.operation,
                    "item": receipt.part.item.model_dump(mode="json"),
                }

        content, artifact = await handler(data)
        receipt = ScheduleReceipt(
            operation_key=key,
            content=content,
            part=ScheduleResultPart.model_validate(
                {
                    "tool_call_id": f"receipt:{key}",
                    "operation": artifact["operation"],
                    "item": artifact["item"],
                }
            ),
        )
        await save_run_receipt(unit_of_work, self.context, run, receipt)
        return content, artifact
