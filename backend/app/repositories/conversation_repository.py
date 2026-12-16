from __future__ import annotations

from uuid import UUID

from sqlalchemy import and_, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.conversations import (
    ConversationThread,
    ConversationThreadStatus,
)
from app.domain.identity import UserContext
from app.models.conversations import ConversationThreadRow
from app.models.runs import AgentRunRow


def conversation_thread_from_row(row: ConversationThreadRow) -> ConversationThread:
    return ConversationThread(
        id=row.id,
        user_id=row.user_id,
        is_primary=row.is_primary,
        title=row.title,
        status=ConversationThreadStatus(row.status),
        summary=row.summary,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class ConversationThreadRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        context: UserContext,
        *,
        thread_id: UUID | None = None,
        title: str | None = None,
    ) -> ConversationThread:
        values = dict(
            user_id=context.user_id,
            title=title,
            status=ConversationThreadStatus.active.value,
            is_primary=False,
        )
        if thread_id is not None:
            values["id"] = thread_id
        row = ConversationThreadRow(**values)
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return conversation_thread_from_row(row)

    async def get(self, context: UserContext, thread_id: UUID) -> ConversationThread | None:
        row = await self.session.scalar(
            select(ConversationThreadRow).where(
                ConversationThreadRow.id == thread_id,
                ConversationThreadRow.user_id == context.user_id,
                ConversationThreadRow.deleted_at.is_(None),
            )
        )
        return conversation_thread_from_row(row) if row else None

    async def primary_ids(self, context: UserContext) -> tuple[UUID, UUID | None] | None:
        # Both the primary thread and its active Run have partial unique indexes.
        row = (
            await self.session.execute(
                select(ConversationThreadRow.id, AgentRunRow.id)
                .outerjoin(
                    AgentRunRow,
                    and_(
                        AgentRunRow.thread_id == ConversationThreadRow.id,
                        AgentRunRow.user_id == ConversationThreadRow.user_id,
                        AgentRunRow.status.in_(("queued", "running")),
                        AgentRunRow.deleted_at.is_(None),
                    ),
                )
                .where(
                    ConversationThreadRow.user_id == context.user_id,
                    ConversationThreadRow.is_primary.is_(True),
                    ConversationThreadRow.deleted_at.is_(None),
                )
            )
        ).one_or_none()
        return (row[0], row[1]) if row else None

    async def get_primary(self, context: UserContext) -> ConversationThread | None:
        row = await self.session.scalar(
            select(ConversationThreadRow).where(
                ConversationThreadRow.user_id == context.user_id,
                ConversationThreadRow.is_primary.is_(True),
                ConversationThreadRow.deleted_at.is_(None),
            )
        )
        return conversation_thread_from_row(row) if row else None

    async def get_or_create_primary(self, context: UserContext) -> ConversationThread:
        statement = (
            insert(ConversationThreadRow)
            .values(
                user_id=context.user_id,
                is_primary=True,
                status=ConversationThreadStatus.active.value,
            )
            .on_conflict_do_nothing(
                index_elements=["user_id"],
                index_where=(
                    ConversationThreadRow.is_primary.is_(True)
                    & ConversationThreadRow.deleted_at.is_(None)
                ),
            )
            .returning(ConversationThreadRow)
        )
        row = (await self.session.execute(statement)).scalar_one_or_none()
        if row is not None:
            return conversation_thread_from_row(row)
        existing = await self.get_primary(context)
        if existing is None:
            raise RuntimeError("Primary conversation conflict was not persisted")
        return existing

    async def update_summary(
        self,
        context: UserContext,
        thread_id: UUID,
        summary: str,
    ) -> ConversationThread | None:
        row = await self.session.scalar(
            update(ConversationThreadRow)
            .where(
                ConversationThreadRow.id == thread_id,
                ConversationThreadRow.user_id == context.user_id,
                ConversationThreadRow.deleted_at.is_(None),
            )
            .values(summary=summary, updated_at=func.now())
            .returning(ConversationThreadRow)
        )
        return conversation_thread_from_row(row) if row else None
