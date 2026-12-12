from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.messages.utils import count_tokens_approximately
from north import ClarificationRequest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent import build_scheduling_tools
from app.agent.clarification_candidates import RunClarificationCandidates
from app.agent.run_result_projection import extract_clarification_payload
from app.agent.tools import AgentCreateCalendarEntryInput
from app.dependencies.scheduling import (
    build_calendar_service,
    build_scheduling_tool_service,
    build_task_service,
)
from app.domain.identity import UserContext
from app.models.calendar import CalendarEntryRow
from app.models.tasks import TaskItemRow
from app.schemas.calendar import SearchCalendarEntriesInput
from app.schemas.tasks import SearchTaskItemsInput


@pytest.mark.parametrize("kind", ["calendar", "task"])
async def test_search_binds_separate_clarification_candidate_sets(
    db_session: AsyncSession, user_context: UserContext, kind: str,
) -> None:
    timestamp = datetime(2026, 11, 13, 9, tzinfo=ZoneInfo("Asia/Shanghai"))
    for title in ["产品会议", "项目会议", "入职体检", "年度体检"]:
        fields = dict(user_id=user_context.user_id, title=title, timezone=user_context.timezone)
        db_session.add(
            CalendarEntryRow(**fields, start_time=timestamp, end_time=timestamp + timedelta(hours=1))
            if kind == "calendar" else TaskItemRow(**fields)
        )
    await db_session.commit()
    binding = RunClarificationCandidates()
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service, clarification_candidates=binding)
    search_name = "search_calendar_entries" if kind == "calendar" else "search_task_items"
    search = next(tool for tool in tools if tool.name == search_name)
    receipts = []
    for index, title in enumerate(["会议", "体检"]):
        args = {"title_query": title}
        if kind == "calendar":
            args.update(local_start="2026-11-13T00:00", local_end="2026-11-14T00:00")
        result = await search.ainvoke({
            "type": "tool_call", "id": f"search-{index}", "name": search.name,
            "args": args,
        })
        receipts.append(json.loads(result.content))
    assert receipts[0]["candidate_set_key"] != receipts[1]["candidate_set_key"]
    binding.ask(question="哪项体检？", candidate_set_key=receipts[1]["candidate_set_key"])
    payload = extract_clarification_payload(ClarificationRequest(question="哪项体检？"), binding)
    assert {candidate.title for candidate in payload.candidates} == {"入职体检", "年度体检"}
    assert all(candidate.kind == kind for candidate in payload.candidates)


@pytest.mark.parametrize("kind", ["calendar", "task"])
@pytest.mark.parametrize("count", [0, 50, 51])
async def test_agent_search_reports_truncation_and_stable_order(
    db_session: AsyncSession, user_context: UserContext, kind: str, count: int,
) -> None:
    timestamp = datetime(2026, 9, 10, 10, tzinfo=ZoneInfo("Asia/Shanghai"))
    # Equal sort fields force the ID tie-breaker; insert in reverse ID order.
    for index in reversed(range(count)):
        fields = dict(id=UUID(int=index + 1), user_id=user_context.user_id,
                      title="范围测试", timezone=user_context.timezone, created_at=timestamp)
        row = (CalendarEntryRow(**fields, start_time=timestamp,
                                end_time=timestamp + timedelta(hours=1))
               if kind == "calendar" else TaskItemRow(**fields))
        db_session.add(row)
    other_fields = dict(user_id=uuid4(), title="范围测试", timezone=user_context.timezone)
    db_session.add(CalendarEntryRow(**other_fields, start_time=timestamp,
                                   end_time=timestamp + timedelta(hours=1))
                   if kind == "calendar" else TaskItemRow(**other_fields))
    await db_session.commit()
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    name = "search_calendar_entries" if kind == "calendar" else "search_task_items"
    tool = next(item for item in tools if item.name == name)
    query = ({"local_start": "2026-09-10T00:00", "local_end": "2026-09-11T00:00"}
             if kind == "calendar" else {"status": "open"})
    result = await tool.ainvoke({"type": "tool_call", "id": "search", "name": name, "args": query})
    receipt = json.loads(result.content)
    assert receipt["has_more"] is (count > 50)
    assert len(receipt["items"]) == min(count, 50)
    assert [item["id"] for item in receipt["items"]] == [str(UUID(int=i + 1)) for i in range(min(count, 50))]
    assert all(receipt["query"][key] == value for key, value in query.items())
    assert len(result.artifact["items"]) == min(count, 50)
    assert all(item["row_version"] == 1 for item in receipt["items"])


async def test_agent_scheduling_tool_schema_hides_trusted_context(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_entry = next(tool for tool in tools if tool.name == "create_calendar_entry")
    search_entries = next(tool for tool in tools if tool.name == "search_calendar_entries")
    reschedule_entry = next(tool for tool in tools if tool.name == "reschedule_calendar_entry")
    cancel_entry = next(tool for tool in tools if tool.name == "cancel_calendar_entry")
    create_task = next(tool for tool in tools if tool.name == "create_task_item")
    search_tasks = next(tool for tool in tools if tool.name == "search_task_items")
    update_task = next(tool for tool in tools if tool.name == "update_task_item")

    assert [tool.name for tool in tools] == [
        "create_calendar_entry",
        "search_calendar_entries",
        "reschedule_calendar_entry",
        "cancel_calendar_entry",
        "create_task_item",
        "search_task_items",
        "update_task_item",
    ]

    schema = create_entry.args_schema.model_json_schema()
    fields = set(schema["properties"])

    assert "title" in fields
    assert "local_date" in fields
    assert "local_start" in fields
    assert "local_end" in fields
    assert "anchor_entry_id" in fields
    assert "expected_anchor_row_version" in fields
    assert "start_time" not in fields
    assert "timezone" not in fields
    assert "user_id" not in fields
    assert "user_id" not in fields
    assert "user_id" not in fields
    assert "created_by_run_id" not in fields
    assert "Defaults to PT0M" in schema["properties"]["reminder"]["description"]
    assert set(search_entries.args_schema.model_json_schema()["properties"]) == {
        "local_start",
        "local_end",
        "title_query",
    }
    assert set(reschedule_entry.args_schema.model_json_schema()["properties"]) == {
        "calendar_entry_id",
        "new_date",
        "new_local_start",
        "new_local_end",
        "new_duration_minutes",
        "expected_row_version",
    }
    assert set(cancel_entry.args_schema.model_json_schema()["properties"]) == {
        "calendar_entry_id",
        "expected_row_version",
        "reason",
    }
    assert set(search_tasks.args_schema.model_json_schema()["properties"]) == {
        "title_query",
        "status",
    }
    assert set(create_task.args_schema.model_json_schema()["properties"]) == {"title"}
    assert set(update_task.args_schema.model_json_schema()["properties"]) == {
        "task_item_id",
        "expected_row_version",
        "new_title",
        "new_status",
    }


async def test_agent_scheduling_tools_inject_run_and_user_context(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    run_id = uuid4()
    service = build_scheduling_tool_service(db_session, user_context, run_id)
    tools = build_scheduling_tools(service)
    create_entry = next(tool for tool in tools if tool.name == "create_calendar_entry")
    create_task = next(tool for tool in tools if tool.name == "create_task_item")

    entry_input = {
        "title": "产品复盘",
        "local_start": "2026-07-10T10:00",
        "participants": ["Alice"],
    }
    task_input = {"title": "整理会议纪要"}
    entry_result = await create_entry.ainvoke(entry_input)
    second_entry_result = await create_entry.ainvoke(
        {
            "title": "客户会议",
            "local_start": "2026-07-10T11:00",
            "reminder": None,
        }
    )
    repeated_entry_result = await create_entry.ainvoke(entry_input)
    task_result = await create_task.ainvoke(task_input)
    second_task_result = await create_task.ainvoke({"title": "回复邮件"})
    repeated_task_result = await create_task.ainvoke(task_input)

    assert entry_result["type"] == "calendar_entry_created"
    assert task_result["type"] == "task_item_created"
    assert repeated_entry_result["calendar_entry"]["id"] == entry_result["calendar_entry"]["id"]
    assert repeated_task_result["task_item"]["id"] == task_result["task_item"]["id"]
    assert second_entry_result["calendar_entry"]["id"] != entry_result["calendar_entry"]["id"]
    assert second_task_result["task_item"]["id"] != task_result["task_item"]["id"]
    assert "calendar_entry_id" not in entry_result
    assert "task_item_id" not in task_result
    assert set(entry_result["calendar_entry"]) == {
        "id",
        "title",
        "timing_kind",
        "local_start",
        "local_end",
        "reminder",
        "status",
        "row_version",
    }
    assert "user_id" not in str(entry_result)
    assert "created_by_run_id" not in str(entry_result)
    assert "requires_follow_up" not in str(entry_result)
    assert set(task_result["task_item"]) == {
        "id",
        "title",
        "status",
        "row_version",
    }

    calendar_service = build_calendar_service(db_session)
    task_service = build_task_service(db_session)
    entries = await calendar_service.search_calendar_entries(
        user_context,
        SearchCalendarEntriesInput(
            start_time="2026-07-10T00:00:00+08:00",
            end_time="2026-07-12T00:00:00+08:00",
        ),
    )
    tasks = await task_service.search_task_items(
        user_context,
        SearchTaskItemsInput(status=None),
    )

    assert len(entries) == 2
    assert len(tasks) == 2
    assert entries[0].user_id == user_context.user_id
    assert entries[0].created_by_run_id == run_id
    assert entries[0].timezone == user_context.timezone
    assert entries[0].start_time.astimezone(ZoneInfo("Asia/Shanghai")) == datetime(
        2026, 7, 10, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")
    )
    assert entries[0].reminder is not None
    assert entries[0].reminder.offset == "PT0M"
    assert entries[0].reminder.anchor == "start_time"
    assert entries[1].reminder is None
    assert tasks[0].user_id == user_context.user_id
    assert tasks[0].created_by_run_id == run_id
    assert tasks[0].timezone == user_context.timezone
    assert "due_at" not in task_result["task_item"]


async def test_agent_tool_message_splits_compact_content_from_full_artifact(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_entry = next(tool for tool in tools if tool.name == "create_calendar_entry")

    result = await create_entry.ainvoke(
        {
            "name": "create_calendar_entry",
            "args": {
                "title": "产品复盘",
                "local_start": "2026-07-10T10:00",
            },
            "id": "call-create",
            "type": "tool_call",
        }
    )

    assert isinstance(result, ToolMessage)
    assert result.response_metadata == {}
    assert result.artifact["type"] == "schedule_item_result"
    assert result.artifact["operation"] == "calendar_entry_created"
    assert result.artifact["item"]["kind"] == "calendar"
    presentation = result.artifact["item"]["value"]
    assert presentation["timezone"] == user_context.timezone
    assert presentation["participants"] == []
    assert presentation["created_at"] is not None
    assert presentation["created_by_run_id"] is not None

    assert isinstance(result.content, str)
    for omitted in ("timezone", "participants", "created_at", "created_by_run_id"):
        assert omitted not in result.content
    assert json.loads(result.content)["calendar_entry"]["local_start"] == (
        "2026-07-10T10:00"
    )
    assert '"start_time":' not in result.content
    start_time = datetime.fromisoformat(presentation["start_time"])
    assert start_time.utcoffset() == timedelta(0)
    assert start_time == datetime(2026, 7, 10, 2, tzinfo=UTC)
    assert len(result.content.encode("utf-8")) <= 600
    assert count_tokens_approximately([result]) <= 120


async def test_empty_agent_searches_replace_list_tools(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_entry = next(tool for tool in tools if tool.name == "create_calendar_entry")
    search_entries = next(tool for tool in tools if tool.name == "search_calendar_entries")
    create_task = next(tool for tool in tools if tool.name == "create_task_item")
    search_tasks = next(tool for tool in tools if tool.name == "search_task_items")
    tomorrow = datetime.now(ZoneInfo(user_context.timezone)) + timedelta(days=1)

    created_entry = await create_entry.ainvoke(
        {
            "title": "空查询日程",
            "local_start": tomorrow.replace(hour=10, minute=0, second=0, microsecond=0)
            .replace(tzinfo=None)
            .isoformat(timespec="minutes"),
        }
    )
    created_task = await create_task.ainvoke({"title": "空查询任务"})

    entries = await search_entries.ainvoke({})
    tasks = await search_tasks.ainvoke({})

    assert [entry["id"] for entry in entries["items"]] == [created_entry["calendar_entry"]["id"]]
    assert [task["id"] for task in tasks["items"]] == [created_task["task_item"]["id"]]


async def test_agent_creates_and_searches_anytime_calendar_entry(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_entry = next(tool for tool in tools if tool.name == "create_calendar_entry")
    search_entries = next(tool for tool in tools if tool.name == "search_calendar_entries")

    created = await create_entry.ainvoke(
        {"title": "提交报告", "local_date": "2026-07-21"}
    )
    entry = created["calendar_entry"]

    assert entry["timing_kind"] == "anytime"
    assert entry["scheduled_date"] == "2026-07-21"
    assert "start_time" not in entry
    assert "end_time" not in entry
    assert "reminder" not in entry
    assert created["conflicts"] == []

    found = await search_entries.ainvoke(
        {"local_start": "2026-07-21T00:00", "local_end": "2026-07-22T00:00"}
    )
    assert [candidate["id"] for candidate in found["items"]] == [entry["id"]]

    with pytest.raises(ValidationError, match="exactly one"):
        AgentCreateCalendarEntryInput(
            title="冲突形状",
            local_date=date(2026, 7, 21),
            local_start="2026-07-21T09:00",
        )


async def test_agent_creates_calendar_entry_after_searched_anchor(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_entry = next(tool for tool in tools if tool.name == "create_calendar_entry")
    search_entries = next(tool for tool in tools if tool.name == "search_calendar_entries")
    dance = await create_entry.ainvoke(
        {
            "title": "跳舞",
            "local_start": "2026-07-23T09:00",
        }
    )
    matches = await search_entries.ainvoke(
        {
            "local_start": "2026-07-23T00:00",
            "local_end": "2026-07-24T00:00",
            "title_query": "跳舞",
        }
    )

    singing = await create_entry.ainvoke(
        {
            "title": "唱歌",
            "anchor_entry_id": matches["items"][0]["id"],
            "expected_anchor_row_version": matches["items"][0]["row_version"],
        }
    )

    assert len(matches["items"]) == 1
    assert singing["calendar_entry"]["title"] == "唱歌"
    assert singing["calendar_entry"]["local_start"] == dance["calendar_entry"]["local_end"]
    assert singing["calendar_entry"]["local_end"] == "2026-07-23T11:00"
    assert singing["calendar_entry"]["reminder"] == {
        "offset": "PT0M",
        "anchor": "start_time",
    }


def test_agent_anchor_input_rejects_direct_time_and_incomplete_version() -> None:
    anchor_id = uuid4()

    with pytest.raises(ValidationError, match="must be provided together"):
        AgentCreateCalendarEntryInput(title="唱歌", anchor_entry_id=anchor_id)
    with pytest.raises(ValidationError, match="exactly one"):
        AgentCreateCalendarEntryInput(
            title="唱歌",
            local_start="2026-07-23T10:00",
            anchor_entry_id=anchor_id,
            expected_anchor_row_version=1,
        )


def test_agent_local_datetime_inputs_reject_timezone_offsets() -> None:
    with pytest.raises(ValidationError, match="pattern"):
        AgentCreateCalendarEntryInput.model_validate(
            {
                "title": "产品复盘",
                "local_start": "2026-07-10T10:00:00+08:00",
            }
        )


async def test_agent_search_and_reschedule_resolve_local_beijing_time(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_entry = next(tool for tool in tools if tool.name == "create_calendar_entry")
    search_entries = next(tool for tool in tools if tool.name == "search_calendar_entries")
    reschedule_entry = next(tool for tool in tools if tool.name == "reschedule_calendar_entry")

    created = await create_entry.ainvoke(
        {
            "title": "吃饭",
            "local_start": "2026-07-14T12:00",
            "local_end": "2026-07-14T13:00",
        }
    )
    matches = await search_entries.ainvoke(
        {
            "local_start": "2026-07-14T12:30",
            "local_end": "2026-07-14T13:30",
            "title_query": "吃饭",
        }
    )
    updated = await reschedule_entry.ainvoke(
        {
            "calendar_entry_id": created["calendar_entry"]["id"],
            "new_local_end": "2026-07-14T17:00",
            "expected_row_version": matches["items"][0]["row_version"],
        }
    )

    assert len(matches["items"]) == 1
    assert updated["calendar_entry"]["local_start"] == "2026-07-14T12:00"
    assert updated["calendar_entry"]["local_end"] == "2026-07-14T17:00"


async def test_agent_reschedule_duration_uses_local_receipt_without_utc(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    tomorrow = (
        datetime.now(ZoneInfo(user_context.timezone)) + timedelta(days=1)
    ).date().isoformat()
    local_start = f"{tomorrow}T16:00"
    local_end = f"{tomorrow}T17:00"

    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_entry = next(tool for tool in tools if tool.name == "create_calendar_entry")
    search_entries = next(tool for tool in tools if tool.name == "search_calendar_entries")
    reschedule_entry = next(tool for tool in tools if tool.name == "reschedule_calendar_entry")

    await create_entry.ainvoke(
        {
            "title": "钓鱼",
            "local_start": local_start,
            "local_end": local_end,
        }
    )
    matches = await search_entries.ainvoke({"title_query": "钓鱼"})
    assert matches["items"][0]["local_start"] == local_start
    assert matches["items"][0]["local_end"] == local_end
    assert "start_time" not in matches["items"][0]
    assert "timezone" not in matches["items"][0]

    updated = await reschedule_entry.ainvoke(
        {
            "calendar_entry_id": matches["items"][0]["id"],
            "new_duration_minutes": 30,
            "expected_row_version": matches["items"][0]["row_version"],
        }
    )
    assert updated["calendar_entry"]["local_start"] == local_start
    assert updated["calendar_entry"]["local_end"] == f"{tomorrow}T16:30"


async def test_agent_task_updates_status_without_time_fields(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_task = next(tool for tool in tools if tool.name == "create_task_item")
    search_tasks = next(tool for tool in tools if tool.name == "search_task_items")
    update_task = next(tool for tool in tools if tool.name == "update_task_item")

    created = await create_task.ainvoke({"title": "交作业"})
    matches = await search_tasks.ainvoke(
        {"title_query": "交作业", "status": "open"}
    )
    updated = await update_task.ainvoke(
        {
            "task_item_id": created["task_item"]["id"],
            "expected_row_version": matches["items"][0]["row_version"],
            "new_status": "completed",
        }
    )

    assert len(matches["items"]) == 1
    assert updated["task_item"]["status"] == "completed"
    assert "due_at" not in updated["task_item"]


async def test_parallel_agent_tool_calls_are_serialized_on_shared_session(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    service = build_scheduling_tool_service(db_session, user_context, uuid4())
    tools = build_scheduling_tools(service)
    create_task = next(tool for tool in tools if tool.name == "create_task_item")

    first, second = await asyncio.gather(
        create_task.ainvoke({"title": "并行任务一"}),
        create_task.ainvoke({"title": "并行任务二"}),
    )

    assert first["task_item"]["id"] != second["task_item"]["id"]
    tasks = await build_task_service(db_session).search_task_items(
        user_context,
        SearchTaskItemsInput(status=None),
    )
    assert {task.title for task in tasks} == {"并行任务一", "并行任务二"}
