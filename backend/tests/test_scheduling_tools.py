from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.scheduling import build_calendar_service, build_task_service
from app.domain.identity import UserContext
from app.schemas.calendar import (
    CancelCalendarEntryInput,
    CreateCalendarEntryInput,
    RescheduleCalendarEntryInput,
    SearchCalendarEntriesInput,
)
from app.schemas.tasks import CreateTaskItemInput, SearchTaskItemsInput, UpdateTaskItemInput
from app.services.calendar_service import CalendarEntryChangedError, CalendarService
from app.services.task_service import TaskItemChangedError, TaskService


@pytest.fixture
def calendar_service(db_session: AsyncSession) -> CalendarService:
    return build_calendar_service(db_session)


@pytest.fixture
def task_service(db_session: AsyncSession) -> TaskService:
    return build_task_service(db_session)


@pytest.mark.parametrize("operation", ["cancel", "add_clock"])
async def test_anytime_mutations_render_date_in_summary(
    calendar_service: CalendarService,
    user_context: UserContext,
    operation: str,
) -> None:
    created = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="年度体检",
            scheduled_date=date(2026, 11, 13),
            timezone=user_context.timezone,
        ),
        created_by_run_id=uuid4(),
        operation_key="create-anytime-summary",
    )
    entry = created.calendar_entry
    if operation == "cancel":
        result = await calendar_service.cancel_calendar_entry_from_agent(
            user_context,
            CancelCalendarEntryInput(
                calendar_entry_id=entry.id, expected_row_version=entry.row_version
            ),
            cancelled_by_run_id=uuid4(),
            operation_key="cancel-anytime-summary",
        )
        assert result.calendar_entry.cancelled_at is not None
    else:
        result = await calendar_service.reschedule_calendar_entry_from_agent(
            user_context,
            RescheduleCalendarEntryInput(
                calendar_entry_id=entry.id,
                expected_row_version=entry.row_version,
                new_start_time=datetime(2026, 11, 13, 9, tzinfo=ZoneInfo("Asia/Shanghai")),
            ),
            updated_by_run_id=uuid4(),
            operation_key="time-anytime-summary",
        )
        assert result.calendar_entry.start_time is not None
    assert "2026-11-13" in result.summary


async def test_create_and_list_calendar_entry(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    result = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="产品复盘",
            start_time=datetime(2026, 7, 10, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
            timezone="Asia/Shanghai",
            participants=["Alice"],
        ),
    )

    entries = await calendar_service.search_calendar_entries(
        user_context,
        SearchCalendarEntriesInput(
            start_time="2026-07-10T00:00:00+08:00",
            end_time="2026-07-11T00:00:00+08:00",
        ),
    )

    assert result.type == "calendar_entry_created"
    assert result.calendar_entry.title == "产品复盘"
    assert result.calendar_entry.user_id == user_context.user_id
    assert result.calendar_entry.end_time == datetime(
        2026, 7, 10, 11, 0, tzinfo=ZoneInfo("Asia/Shanghai")
    )
    assert entries == [result.calendar_entry]


async def test_calendar_conflict_detection_warns_but_creates_overlapping_entry(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    first = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="晨会",
            start_time=datetime(2026, 7, 11, 8, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
            timezone="Asia/Shanghai",
        ),
    )

    overlaps = await calendar_service.search_calendar_entries(
        user_context,
        SearchCalendarEntriesInput(
            start_time=datetime(2026, 7, 11, 8, 30, tzinfo=ZoneInfo("Asia/Shanghai")),
            end_time=datetime(2026, 7, 11, 9, 30, tzinfo=ZoneInfo("Asia/Shanghai")),
        ),
    )
    created_with_warning = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="产品会",
            start_time=datetime(2026, 7, 11, 8, 30, tzinfo=ZoneInfo("Asia/Shanghai")),
            timezone="Asia/Shanghai",
        ),
    )
    entries = await calendar_service.search_calendar_entries(
        user_context,
        SearchCalendarEntriesInput(
            start_time="2026-07-11T00:00:00+08:00",
            end_time="2026-07-12T00:00:00+08:00",
        ),
    )

    assert first.type == "calendar_entry_created"
    assert [entry.title for entry in overlaps] == ["晨会"]
    assert created_with_warning.type == "calendar_entry_created"
    assert [entry.title for entry in created_with_warning.conflicts] == ["晨会"]
    assert [entry.title for entry in entries] == ["晨会", "产品会"]


async def test_calendar_conflict_detection_allows_adjacent_entries(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="晨会",
            start_time=datetime(2026, 7, 11, 8, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
            timezone="Asia/Shanghai",
        ),
    )

    adjacent = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="产品会",
            start_time=datetime(2026, 7, 11, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
            timezone="Asia/Shanghai",
        ),
    )

    assert adjacent.type == "calendar_entry_created"


async def test_calendar_creation_derives_time_from_locked_anchor(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    dance = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="跳舞",
            start_time="2026-07-23T09:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )

    singing = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="唱歌",
            timezone="Asia/Shanghai",
            anchor_entry_id=dance.calendar_entry.id,
            expected_anchor_row_version=dance.calendar_entry.row_version,
        ),
    )

    assert singing.calendar_entry.title == "唱歌"
    assert singing.calendar_entry.start_time == dance.calendar_entry.end_time
    assert singing.calendar_entry.end_time == dance.calendar_entry.end_time + timedelta(hours=1)
    assert singing.conflicts == []


async def test_calendar_anchor_rejects_stale_or_anytime_entry(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    dance = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="跳舞",
            start_time="2026-07-23T09:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )
    stale_row_version = dance.calendar_entry.row_version
    await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=dance.calendar_entry.id,
            new_start_time="2026-07-23T10:00:00+08:00",
            expected_row_version=stale_row_version,
        ),
        updated_by_run_id=uuid4(),
        operation_key="move-dance",
    )

    with pytest.raises(CalendarEntryChangedError, match="Anchor calendar entry changed"):
        await calendar_service.create_calendar_entry_from_agent(
            user_context,
            CreateCalendarEntryInput(
                title="唱歌",
                timezone="Asia/Shanghai",
                anchor_entry_id=dance.calendar_entry.id,
                expected_anchor_row_version=stale_row_version,
            ),
        )

    anytime = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="提交报告",
            scheduled_date="2026-07-24",
            timezone="Asia/Shanghai",
        ),
    )
    with pytest.raises(ValueError, match="has no end time"):
        await calendar_service.create_calendar_entry_from_agent(
            user_context,
            CreateCalendarEntryInput(
                title="庆祝",
                timezone="Asia/Shanghai",
                anchor_entry_id=anytime.calendar_entry.id,
                expected_anchor_row_version=anytime.calendar_entry.row_version,
            ),
        )


def test_calendar_input_rejects_naive_datetime() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        CreateCalendarEntryInput(
            title="无时区会议",
            start_time=datetime(2026, 7, 11, 8, 0),
            timezone="Asia/Shanghai",
        )


def test_calendar_search_rejects_reversed_interval() -> None:
    with pytest.raises(ValidationError, match="start_time must be before end_time"):
        SearchCalendarEntriesInput(
            start_time="2026-07-11T10:00:00+08:00",
            end_time="2026-07-11T09:00:00+08:00",
        )


async def test_calendar_creation_rejects_end_before_start(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    with pytest.raises(ValidationError, match="end_time must be after start_time"):
        await calendar_service.create_calendar_entry_from_agent(
            user_context,
            CreateCalendarEntryInput(
                title="反向会议",
                start_time=datetime(2026, 7, 11, 9, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
                end_time=datetime(2026, 7, 11, 8, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
                timezone="Asia/Shanghai",
            ),
        )


async def test_conflicts_compare_absolute_instants_across_offsets(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="上海会议",
            start_time="2026-07-11T08:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )

    result = await calendar_service.search_calendar_entries(
        user_context,
        SearchCalendarEntriesInput(
            start_time=datetime.fromisoformat("2026-07-11T00:30:00+00:00"),
            end_time=datetime.fromisoformat("2026-07-11T01:00:00+00:00"),
        ),
    )

    assert [entry.title for entry in result] == ["上海会议"]


async def test_create_and_list_task_item(
    task_service: TaskService,
    user_context: UserContext,
) -> None:
    result = await task_service.create_task_item_from_agent(
        user_context,
        CreateTaskItemInput(
            title="整理周报",
            due_at=datetime(2026, 7, 10, 18, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
            timezone="Asia/Shanghai",
        ),
    )

    tasks = await task_service.search_task_items(
        user_context,
        SearchTaskItemsInput(status=None),
    )

    assert result.type == "task_item_created"
    assert result.task_item.title == "整理周报"
    assert result.task_item.user_id == user_context.user_id
    assert tasks == [result.task_item]


async def test_empty_task_search_is_bounded(
    task_service: TaskService,
    user_context: UserContext,
) -> None:
    for index in range(52):
        await task_service.create_task_item_from_agent(
            user_context,
            CreateTaskItemInput(title=f"任务 {index}", timezone="Asia/Shanghai"),
        )

    tasks = await task_service.search_task_items(
        user_context,
        SearchTaskItemsInput(status=None),
    )

    assert len(tasks) == 50


async def test_search_and_update_multiple_tasks_in_one_run(
    task_service: TaskService,
    user_context: UserContext,
) -> None:
    first = await task_service.create_task_item_from_agent(
        user_context,
        CreateTaskItemInput(title="整理周报", timezone="Asia/Shanghai"),
    )
    second = await task_service.create_task_item_from_agent(
        user_context,
        CreateTaskItemInput(title="提交报销", timezone="Asia/Shanghai"),
    )
    matches = await task_service.search_task_items(
        user_context,
        SearchTaskItemsInput(title_query="报"),
    )
    run_id = uuid4()
    completed = await task_service.update_task_item_from_agent(
        user_context,
        UpdateTaskItemInput(
            task_item_id=first.task_item.id,
            expected_row_version=first.task_item.row_version,
            new_status="completed",
        ),
        updated_by_run_id=run_id,
        operation_key="complete-weekly-report",
    )
    moved = await task_service.update_task_item_from_agent(
        user_context,
        UpdateTaskItemInput(
            task_item_id=second.task_item.id,
            expected_row_version=second.task_item.row_version,
            new_due_at="2026-07-13T18:00:00+08:00",
        ),
        updated_by_run_id=run_id,
        operation_key="move-expense-report",
    )
    repeated = await task_service.update_task_item_from_agent(
        user_context,
        UpdateTaskItemInput(
            task_item_id=second.task_item.id,
            expected_row_version=second.task_item.row_version,
            new_due_at="2026-07-13T18:00:00+08:00",
        ),
        updated_by_run_id=run_id,
        operation_key="move-expense-report",
    )

    assert {task.id for task in matches} == {first.task_item.id, second.task_item.id}
    assert completed.task_item.status.value == "completed"
    assert moved.task_item.due_at is not None
    assert moved.task_item.updated_by_run_id == run_id
    assert repeated.task_item.id == moved.task_item.id


async def test_update_task_rejects_stale_selected_version(
    task_service: TaskService,
    user_context: UserContext,
) -> None:
    created = await task_service.create_task_item_from_agent(
        user_context,
        CreateTaskItemInput(title="整理纪要", timezone="Asia/Shanghai"),
    )
    await task_service.update_task_item_from_agent(
        user_context,
        UpdateTaskItemInput(
            task_item_id=created.task_item.id,
            expected_row_version=created.task_item.row_version,
            new_title="整理会议纪要",
        ),
        updated_by_run_id=uuid4(),
        operation_key="rename",
    )

    with pytest.raises(TaskItemChangedError, match="changed after it was selected"):
        await task_service.update_task_item_from_agent(
            user_context,
            UpdateTaskItemInput(
                task_item_id=created.task_item.id,
                expected_row_version=created.task_item.row_version,
                new_status="cancelled",
            ),
            updated_by_run_id=uuid4(),
            operation_key="cancel",
        )


async def test_search_and_reschedule_calendar_entry_preserves_event_details(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    created = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="产品会议",
            start_time="2026-07-11T08:00:00+08:00",
            end_time="2026-07-11T09:30:00+08:00",
            timezone="Asia/Shanghai",
            participants=["Alice"],
        ),
    )
    matches = await calendar_service.search_calendar_entries(
        user_context,
        SearchCalendarEntriesInput(
            start_time="2026-07-11T00:00:00+08:00",
            end_time="2026-07-12T00:00:00+08:00",
            title_query="会议",
        ),
    )
    update_run_id = uuid4()
    moved = await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=matches[0].id,
            new_date="2026-07-12",
            expected_row_version=matches[0].row_version,
        ),
        updated_by_run_id=update_run_id,
        operation_key="move-product-meeting",
    )
    repeated = await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=matches[0].id,
            new_start_time="2026-07-13T08:00:00+08:00",
            expected_row_version=matches[0].row_version,
        ),
        updated_by_run_id=update_run_id,
        operation_key="move-product-meeting",
    )

    assert [entry.id for entry in matches] == [created.calendar_entry.id]
    assert moved.previous_start_time.isoformat() == "2026-07-11T00:00:00+00:00"
    assert moved.calendar_entry.start_time.isoformat() == "2026-07-12T00:00:00+00:00"
    assert moved.calendar_entry.end_time is not None
    assert moved.calendar_entry.end_time - moved.calendar_entry.start_time == timedelta(
        hours=1, minutes=30
    )
    assert moved.calendar_entry.title == "产品会议"
    assert moved.calendar_entry.participants == ["Alice"]
    assert moved.calendar_entry.timezone == "Asia/Shanghai"
    assert moved.calendar_entry.updated_by_run_id == update_run_id
    assert repeated.calendar_entry.start_time == moved.calendar_entry.start_time


async def test_reschedule_rejects_stale_selected_version(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    created = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="评审会",
            start_time="2026-07-11T10:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )
    selected = created.calendar_entry
    await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=selected.id,
            new_start_time="2026-07-12T10:00:00+08:00",
            expected_row_version=selected.row_version,
        ),
        updated_by_run_id=uuid4(),
        operation_key="first-move",
    )

    with pytest.raises(CalendarEntryChangedError, match="changed after it was selected"):
        await calendar_service.reschedule_calendar_entry_from_agent(
            user_context,
            RescheduleCalendarEntryInput(
                calendar_entry_id=selected.id,
                new_start_time="2026-07-13T10:00:00+08:00",
                expected_row_version=selected.row_version,
            ),
            updated_by_run_id=uuid4(),
            operation_key="stale-move",
        )


async def test_reschedule_can_change_only_end_time_and_rejects_noop(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    created = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="吃饭",
            start_time="2026-07-14T12:00:00+08:00",
            end_time="2026-07-14T13:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )

    extended = await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=created.calendar_entry.id,
            new_end_time="2026-07-14T17:00:00+08:00",
            expected_row_version=created.calendar_entry.row_version,
        ),
        updated_by_run_id=uuid4(),
        operation_key="extend-lunch",
    )

    assert extended.previous_start_time == created.calendar_entry.start_time
    assert extended.previous_end_time == created.calendar_entry.end_time
    assert extended.calendar_entry.start_time == created.calendar_entry.start_time
    assert extended.calendar_entry.end_time == datetime(
        2026, 7, 14, 17, 0, tzinfo=ZoneInfo("Asia/Shanghai")
    )

    with pytest.raises(ValueError, match="already has the requested time range"):
        await calendar_service.reschedule_calendar_entry_from_agent(
            user_context,
            RescheduleCalendarEntryInput(
                calendar_entry_id=extended.calendar_entry.id,
                new_end_time="2026-07-14T17:00:00+08:00",
                expected_row_version=extended.calendar_entry.row_version,
            ),
            updated_by_run_id=uuid4(),
            operation_key="noop-extension",
        )


async def test_reschedule_duration_shortens_entry_without_moving_adjacent_entry(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    fishing = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="钓鱼",
            start_time="2026-07-24T16:00:00+08:00",
            end_time="2026-07-24T17:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )
    shopping = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="超市",
            start_time="2026-07-24T17:00:00+08:00",
            end_time="2026-07-24T18:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )

    shortened = await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=fishing.calendar_entry.id,
            new_duration_minutes=30,
            expected_row_version=fishing.calendar_entry.row_version,
        ),
        updated_by_run_id=uuid4(),
        operation_key="shorten-fishing",
    )

    assert shortened.calendar_entry.start_time == fishing.calendar_entry.start_time
    assert shortened.calendar_entry.row_version == fishing.calendar_entry.row_version + 1
    assert shortened.calendar_entry.end_time == datetime(
        2026, 7, 24, 16, 30, tzinfo=ZoneInfo("Asia/Shanghai")
    )
    assert shortened.conflicts == []
    persisted_shopping = await calendar_service.get_calendar_entry(
        user_context, shopping.calendar_entry.id
    )
    assert persisted_shopping is not None
    assert persisted_shopping.row_version == shopping.calendar_entry.row_version
    assert persisted_shopping.start_time == shopping.calendar_entry.start_time
    assert persisted_shopping.end_time == shopping.calendar_entry.end_time


async def test_multiple_calendar_updates_and_cancellations_in_one_run(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    entries = []
    for index, title in enumerate(("晨会", "评审", "访谈", "复盘"), start=8):
        entries.append(
            (
                await calendar_service.create_calendar_entry_from_agent(
                    user_context,
                    CreateCalendarEntryInput(
                        title=title,
                        start_time=f"2026-07-11T{index:02d}:00:00+08:00",
                        timezone="Asia/Shanghai",
                    ),
                )
            ).calendar_entry
        )
    run_id = uuid4()

    first_move = await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=entries[0].id,
            new_date="2026-07-12",
            expected_row_version=entries[0].row_version,
        ),
        updated_by_run_id=run_id,
        operation_key="move-morning-meeting",
    )
    second_move = await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=entries[1].id,
            new_date="2026-07-13",
            expected_row_version=entries[1].row_version,
        ),
        updated_by_run_id=run_id,
        operation_key="move-review",
    )
    first_cancel = await calendar_service.cancel_calendar_entry_from_agent(
        user_context,
        CancelCalendarEntryInput(
            calendar_entry_id=entries[2].id,
            expected_row_version=entries[2].row_version,
        ),
        cancelled_by_run_id=run_id,
        operation_key="cancel-interview",
    )
    second_cancel = await calendar_service.cancel_calendar_entry_from_agent(
        user_context,
        CancelCalendarEntryInput(
            calendar_entry_id=entries[3].id,
            expected_row_version=entries[3].row_version,
        ),
        cancelled_by_run_id=run_id,
        operation_key="cancel-retrospective",
    )
    repeated_move = await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=entries[0].id,
            new_date="2026-07-12",
            expected_row_version=entries[0].row_version,
        ),
        updated_by_run_id=run_id,
        operation_key="move-morning-meeting",
    )

    assert first_move.calendar_entry.id == entries[0].id
    assert second_move.calendar_entry.id == entries[1].id
    assert repeated_move.calendar_entry.id == first_move.calendar_entry.id
    assert first_cancel.calendar_entry.id == entries[2].id
    assert second_cancel.calendar_entry.id == entries[3].id
    assert first_move.calendar_entry.updated_operation_key == "move-morning-meeting"
    assert second_cancel.calendar_entry.cancelled_operation_key == "cancel-retrospective"


async def test_cancel_calendar_entry_is_soft_deleted_and_idempotent(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    created = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="客户会议",
            start_time="2026-07-11T08:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )
    run_id = uuid4()
    input_data = CancelCalendarEntryInput(
        calendar_entry_id=created.calendar_entry.id,
        expected_row_version=created.calendar_entry.row_version,
        reason="客户改期",
    )

    cancelled = await calendar_service.cancel_calendar_entry_from_agent(
        user_context,
        input_data,
        cancelled_by_run_id=run_id,
        operation_key="cancel-client-meeting",
    )
    repeated = await calendar_service.cancel_calendar_entry_from_agent(
        user_context,
        input_data,
        cancelled_by_run_id=run_id,
        operation_key="cancel-client-meeting",
    )
    repeated_in_another_run = await calendar_service.cancel_calendar_entry_from_agent(
        user_context,
        input_data,
        cancelled_by_run_id=uuid4(),
        operation_key="cancel-client-meeting-again",
    )

    assert cancelled.type == "calendar_entry_cancelled"
    assert cancelled.calendar_entry.cancelled_at is not None
    assert cancelled.calendar_entry.cancelled_by_run_id == run_id
    assert cancelled.calendar_entry.cancellation_reason == "客户改期"
    assert repeated.calendar_entry.id == cancelled.calendar_entry.id
    assert repeated_in_another_run.calendar_entry.id == cancelled.calendar_entry.id
    assert (
        await calendar_service.search_calendar_entries(
            user_context,
            SearchCalendarEntriesInput(
                start_time="2026-07-11T00:00:00+08:00",
                end_time="2026-07-12T00:00:00+08:00",
            ),
        )
        == []
    )


async def test_cancel_rejects_stale_selected_version(
    calendar_service: CalendarService,
    user_context: UserContext,
) -> None:
    created = await calendar_service.create_calendar_entry_from_agent(
        user_context,
        CreateCalendarEntryInput(
            title="评审会",
            start_time="2026-07-11T10:00:00+08:00",
            timezone="Asia/Shanghai",
        ),
    )
    selected = created.calendar_entry
    await calendar_service.reschedule_calendar_entry_from_agent(
        user_context,
        RescheduleCalendarEntryInput(
            calendar_entry_id=selected.id,
            new_date="2026-07-12",
            expected_row_version=selected.row_version,
        ),
        updated_by_run_id=uuid4(),
        operation_key="move-before-cancel",
    )

    with pytest.raises(CalendarEntryChangedError, match="search again before cancelling"):
        await calendar_service.cancel_calendar_entry_from_agent(
            user_context,
            CancelCalendarEntryInput(
                calendar_entry_id=selected.id,
                expected_row_version=selected.row_version,
            ),
            cancelled_by_run_id=uuid4(),
            operation_key="stale-cancel",
        )
