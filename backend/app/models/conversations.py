from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ConversationThreadRow(TimestampMixin, Base):
    __tablename__ = "conversation_threads"
    __table_args__ = (
        Index(
            "ix_conversation_threads_user_updated",
            "user_id",
            "updated_at",
        ),
        Index(
            "uq_conversation_threads_primary_user",
            "user_id",
            unique=True,
            postgresql_where=text("is_primary IS TRUE AND deleted_at IS NULL"),
        ),
        CheckConstraint(
            "status IN ('active', 'archived')",
            name="ck_conversation_thread_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    title: Mapped[str | None] = mapped_column(String(240), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    summary: Mapped[str | None] = mapped_column(String(8000), nullable=True)
    summary_through_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )


class ConversationStateRow(Base):
    __tablename__ = "conversation_states"
    __table_args__ = (
        CheckConstraint(
            "interaction_schema_version IS NULL OR interaction_schema_version >= 1",
            name="ck_conversation_state_interaction_schema_version",
        ),
        CheckConstraint(
            "(interaction_type IS NULL AND interaction_schema_version IS NULL "
            "AND interaction_source_run_id IS NULL AND interaction_prompt IS NULL "
            "AND interaction_payload = '{}'::jsonb AND expires_at IS NULL) OR "
            "(interaction_type IS NOT NULL AND interaction_schema_version IS NOT NULL "
            "AND interaction_source_run_id IS NOT NULL AND interaction_prompt IS NOT NULL "
            "AND expires_at IS NOT NULL)",
            name="ck_conversation_state_interaction_complete",
        ),
    )

    thread_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    interaction_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    interaction_schema_version: Mapped[int | None] = mapped_column(nullable=True)
    interaction_source_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    interaction_prompt: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    interaction_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(nullable=False, default=1)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
