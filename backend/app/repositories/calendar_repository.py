from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import DateTime, and_, cast, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.calendar import CalendarEntry, CalendarEntryCreate, CalendarTimingKind, Reminder
from app.domain.identity import UserContext
from app.models.calendar import CalendarEntryRow


class CalendarEntryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, context: UserContext, data: CalendarEntryCreate) -> CalendarEntry:
        row = CalendarEntryRow(
            user_id=context.user_id,
            title=data.title,
            timing_kind=data.timing_kind.value,
            scheduled_date=data.scheduled_date,
            start_time=data.start_time,
            end_time=data.end_time,
            timezone=data.timezone,
            participants=data.participants,
            reminder=data.reminder.model_dump() if data.reminder else None,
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
        status: Literal["current", "scheduled", "completed", "cancelled", "all"],
        start_time: datetime | None,
        end_time: datetime | None,
        start_date: date | None,
        end_date: date | None,
        cursor_start_time: datetime | None,
        cursor_id: UUID | None,
        limit: int,
    ) -> list[CalendarEntry]:
        conditions = [
            CalendarEntryRow.user_id == context.user_id,
        ]
        if status == "current":
            conditions.append(CalendarEntryRow.deleted_at.is_(None))
        elif status == "scheduled":
            conditions.extend(
                [
                    CalendarEntryRow.deleted_at.is_(None),
                    CalendarEntryRow.completed_at.is_(None),
                ]
            )
        elif status == "completed":
            conditions.extend(
                [
                    CalendarEntryRow.deleted_at.is_(None),
                    CalendarEntryRow.completed_at.is_not(None),
                ]
            )
        elif status == "cancelled":
            conditions.append(CalendarEntryRow.deleted_at.is_not(None))
        timed_conditions = [CalendarEntryRow.timing_kind == "timed"]
        anytime_conditions = [CalendarEntryRow.timing_kind == "anytime"]
        if start_time is not None:
            timed_conditions.append(CalendarEntryRow.start_time >= start_time)
        if end_time is not None:
            timed_conditions.append(CalendarEntryRow.start_time < end_time)
        if start_date is not None:
            anytime_conditions.append(CalendarEntryRow.scheduled_date >= start_date)
        if end_date is not None:
            anytime_conditions.append(CalendarEntryRow.scheduled_date < end_date)
        conditions.append(or_(and_(*timed_conditions), and_(*anytime_conditions)))
        sort_time = func.coalesce(
            CalendarEntryRow.start_time,
            cast(CalendarEntryRow.scheduled_date, DateTime(timezone=True)),
        )
        if cursor_start_time is not None and cursor_id is not None:
            conditions.append(
                or_(
                    sort_time > cursor_start_time,
                    and_(
                        sort_time == cursor_start_time,
                        CalendarEntryRow.id > cursor_id,
                    ),
                )
            )
        result = await self.session.scalars(
            select(CalendarEntryRow)
            .where(*conditions)
            .order_by(sort_time.asc(), CalendarEntryRow.id.asc())
            .limit(limit)
        )
        return [_from_row(row) for row in result]

    async def search_active(
        self,
        context: UserContext,
        *,
        start_time: datetime,
        end_time: datetime,
        start_date: date,
        end_date: date,
        title_query: str | None = None,
        limit: int = 50,
    ) -> list[CalendarEntry]:
        conditions = [
            CalendarEntryRow.user_id == context.user_id,
            CalendarEntryRow.deleted_at.is_(None),
            CalendarEntryRow.completed_at.is_(None),
            or_(
                and_(
                    CalendarEntryRow.timing_kind == "timed",
                    CalendarEntryRow.start_time < end_time,
                    func.coalesce(
                        CalendarEntryRow.end_time,
                        CalendarEntryRow.start_time + timedelta(hours=1),
                    )
                    > start_time,
                ),
                and_(
                    CalendarEntryRow.timing_kind == "anytime",
                    CalendarEntryRow.scheduled_date >= start_date,
                    CalendarEntryRow.scheduled_date < end_date,
                ),
            ),
        ]
        if title_query:
            conditions.append(CalendarEntryRow.title.ilike(f"%{title_query}%"))
        result = await self.session.scalars(
            select(CalendarEntryRow)
            .where(*conditions)
            .order_by(
                func.coalesce(
                    CalendarEntryRow.start_time,
                    cast(CalendarEntryRow.scheduled_date, DateTime(timezone=True)),
                ).asc(),
                CalendarEntryRow.id.asc(),
            )
            .limit(limit)
        )
        return [_from_row(row) for row in result]

    async def get(self, context: UserContext, entry_id: UUID) -> CalendarEntry | None:
        row = await self.session.scalar(
            select(CalendarEntryRow).where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.deleted_at.is_(None),
            )
        )
        return _from_row(row) if row else None

    async def get_for_update(
        self,
        context: UserContext,
        entry_id: UUID,
    ) -> CalendarEntry | None:
        row = await self.session.scalar(
            select(CalendarEntryRow)
            .where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.deleted_at.is_(None),
            )
            .with_for_update()
        )
        return _from_row(row) if row else None

    async def get_including_cancelled(
        self,
        context: UserContext,
        entry_id: UUID,
    ) -> CalendarEntry | None:
        row = await self.session.scalar(
            select(CalendarEntryRow).where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
            )
        )
        return _from_row(row) if row else None

    async def get_by_updated_operation(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str,
    ) -> CalendarEntry | None:
        row = await self.session.scalar(
            select(CalendarEntryRow).where(
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.updated_by_run_id == run_id,
                CalendarEntryRow.updated_operation_key == operation_key,
                CalendarEntryRow.deleted_at.is_(None),
            )
        )
        return _from_row(row) if row else None

    async def reschedule(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        timing_kind: CalendarTimingKind,
        scheduled_date: date | None,
        start_time: datetime | None,
        end_time: datetime | None,
        expected_row_version: int,
        updated_by_run_id: UUID,
        operation_key: str,
    ) -> CalendarEntry | None:
        row = await self.session.scalar(
            update(CalendarEntryRow)
            .where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.row_version == expected_row_version,
                CalendarEntryRow.deleted_at.is_(None),
                CalendarEntryRow.completed_at.is_(None),
            )
            .values(
                timing_kind=timing_kind.value,
                scheduled_date=scheduled_date,
                start_time=start_time,
                end_time=end_time,
                reminder=(
                    None if timing_kind is CalendarTimingKind.anytime else CalendarEntryRow.reminder
                ),
                updated_by_run_id=updated_by_run_id,
                updated_operation_key=operation_key,
                row_version=CalendarEntryRow.row_version + 1,
                updated_at=func.now(),
            )
            .returning(CalendarEntryRow)
        )
        return _from_row(row) if row else None

    async def update_from_ui(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        title: str,
        timing_kind: CalendarTimingKind,
        scheduled_date: date | None,
        start_time: datetime | None,
        end_time: datetime | None,
        expected_row_version: int,
    ) -> CalendarEntry | None:
        row = await self.session.scalar(
            update(CalendarEntryRow)
            .where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.row_version == expected_row_version,
                CalendarEntryRow.deleted_at.is_(None),
                CalendarEntryRow.completed_at.is_(None),
            )
            .values(
                title=title,
                timing_kind=timing_kind.value,
                scheduled_date=scheduled_date,
                start_time=start_time,
                end_time=end_time,
                reminder=(
                    None if timing_kind is CalendarTimingKind.anytime else CalendarEntryRow.reminder
                ),
                updated_by_run_id=None,
                updated_operation_key=None,
                row_version=CalendarEntryRow.row_version + 1,
                updated_at=func.now(),
            )
            .returning(CalendarEntryRow)
        )
        return _from_row(row) if row else None

    async def get_by_cancelled_operation(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str,
    ) -> CalendarEntry | None:
        row = await self.session.scalar(
            select(CalendarEntryRow).where(
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.cancelled_by_run_id == run_id,
                CalendarEntryRow.cancelled_operation_key == operation_key,
                CalendarEntryRow.deleted_at.is_not(None),
            )
        )
        return _from_row(row) if row else None

    async def cancel(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        expected_row_version: int,
        cancelled_by_run_id: UUID,
        operation_key: str,
        cancellation_reason: str | None,
    ) -> CalendarEntry | None:
        now = func.now()
        row = await self.session.scalar(
            update(CalendarEntryRow)
            .where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.row_version == expected_row_version,
                CalendarEntryRow.deleted_at.is_(None),
                CalendarEntryRow.completed_at.is_(None),
            )
            .values(
                deleted_at=now,
                updated_at=now,
                cancelled_by_run_id=cancelled_by_run_id,
                cancelled_operation_key=operation_key,
                cancellation_reason=cancellation_reason,
                row_version=CalendarEntryRow.row_version + 1,
            )
            .returning(CalendarEntryRow)
        )
        return _from_row(row) if row else None

    async def get_by_created_run(
        self,
        context: UserContext,
        run_id: UUID,
        operation_key: str | None = None,
    ) -> CalendarEntry | None:
        conditions = [
            CalendarEntryRow.user_id == context.user_id,
            CalendarEntryRow.created_by_run_id == run_id,
            CalendarEntryRow.deleted_at.is_(None),
        ]
        if operation_key is not None:
            conditions.append(CalendarEntryRow.created_operation_key == operation_key)
        row = await self.session.scalar(select(CalendarEntryRow).where(*conditions))
        return _from_row(row) if row else None

    async def cancel_from_ui(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        expected_row_version: int,
    ) -> CalendarEntry | None:
        now = func.now()
        row = await self.session.scalar(
            update(CalendarEntryRow)
            .where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.row_version == expected_row_version,
                CalendarEntryRow.deleted_at.is_(None),
                CalendarEntryRow.completed_at.is_(None),
            )
            .values(
                deleted_at=now,
                updated_at=now,
                cancelled_by_run_id=None,
                cancelled_operation_key=None,
                cancellation_reason=None,
                row_version=CalendarEntryRow.row_version + 1,
            )
            .returning(CalendarEntryRow)
        )
        return _from_row(row) if row else None

    async def complete_from_ui(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        expected_row_version: int,
    ) -> CalendarEntry | None:
        now = func.now()
        row = await self.session.scalar(
            update(CalendarEntryRow)
            .where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.row_version == expected_row_version,
                CalendarEntryRow.deleted_at.is_(None),
                CalendarEntryRow.completed_at.is_(None),
            )
            .values(
                completed_at=now,
                row_version=CalendarEntryRow.row_version + 1,
                updated_at=now,
            )
            .returning(CalendarEntryRow)
        )
        return _from_row(row) if row else None

    async def reopen_from_ui(
        self,
        context: UserContext,
        *,
        entry_id: UUID,
        expected_row_version: int,
    ) -> CalendarEntry | None:
        row = await self.session.scalar(
            update(CalendarEntryRow)
            .where(
                CalendarEntryRow.id == entry_id,
                CalendarEntryRow.user_id == context.user_id,
                CalendarEntryRow.row_version == expected_row_version,
                CalendarEntryRow.deleted_at.is_(None),
                CalendarEntryRow.completed_at.is_not(None),
            )
            .values(
                completed_at=None,
                row_version=CalendarEntryRow.row_version + 1,
                updated_at=func.now(),
            )
            .returning(CalendarEntryRow)
        )
        return _from_row(row) if row else None

    async def list_overlapping(
        self,
        context: UserContext,
        *,
        start_time: datetime,
        end_time: datetime,
        default_duration: timedelta,
        exclude_entry_id: UUID | None = None,
    ) -> list[CalendarEntry]:
        effective_end = func.coalesce(
            CalendarEntryRow.end_time,
            CalendarEntryRow.start_time + default_duration,
        )
        conditions = [
            CalendarEntryRow.user_id == context.user_id,
            CalendarEntryRow.deleted_at.is_(None),
            CalendarEntryRow.completed_at.is_(None),
            CalendarEntryRow.timing_kind == "timed",
            CalendarEntryRow.start_time < end_time,
            effective_end > start_time,
        ]
        if exclude_entry_id is not None:
            conditions.append(CalendarEntryRow.id != exclude_entry_id)
        result = await self.session.scalars(
            select(CalendarEntryRow).where(*conditions).order_by(CalendarEntryRow.start_time.asc())
        )
        return [_from_row(row) for row in result]


def _from_row(row: CalendarEntryRow) -> CalendarEntry:
    return CalendarEntry(
        id=row.id,
        row_version=row.row_version,
        user_id=row.user_id,
        title=row.title,
        timing_kind=CalendarTimingKind(row.timing_kind),
        scheduled_date=row.scheduled_date,
        start_time=row.start_time,
        end_time=row.end_time,
        timezone=row.timezone,
        participants=row.participants,
        reminder=Reminder.model_validate(row.reminder) if row.reminder else None,
        created_by_run_id=row.created_by_run_id,
        created_operation_key=row.created_operation_key,
        updated_by_run_id=row.updated_by_run_id,
        updated_operation_key=row.updated_operation_key,
        cancelled_by_run_id=row.cancelled_by_run_id,
        cancelled_operation_key=row.cancelled_operation_key,
        cancellation_reason=row.cancellation_reason,
        cancelled_at=row.deleted_at,
        completed_at=row.completed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
