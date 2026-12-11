from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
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


class AgentRunRow(TimestampMixin, Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_user_thread_created", "user_id", "thread_id", "created_at"),
        Index("ix_agent_runs_user_created", "user_id", "created_at"),
        Index(
            "uq_agent_runs_active_thread",
            "user_id",
            "thread_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running') AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    thread_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    error: Mapped[str | None] = mapped_column(String(4000), nullable=True)
    message_count: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    first_human_message: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    last_ai_message: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentRunEventRow(Base):
    __tablename__ = "agent_run_events"
    __table_args__ = (
        Index("uq_agent_run_events_thread_seq", "thread_id", "seq", unique=True),
        Index(
            "ix_agent_run_events_user_thread_category_seq",
            "user_id",
            "thread_id",
            "category",
            "seq",
        ),
        Index("ix_agent_run_events_user_run_seq", "user_id", "run_id", "seq"),
        Index(
            "uq_agent_run_events_message_role",
            "user_id",
            "run_id",
            "event_type",
            unique=True,
            postgresql_where=text("event_type IN ('message.human', 'message.ai')"),
        ),
        Index(
            "uq_agent_run_events_execution_input",
            "user_id",
            "run_id",
            unique=True,
            postgresql_where=text("event_type = 'agent.input'"),
        ),
        CheckConstraint(
            "extension_schema_version IS NULL OR extension_schema_version >= 1",
            name="ck_agent_run_event_extension_schema_version",
        ),
        CheckConstraint(
            "(extension_kind IS NULL AND extension_schema_version IS NULL "
            "AND extension_payload = '{}'::jsonb) OR "
            "(extension_kind IS NOT NULL AND char_length(extension_kind) > 0 "
            "AND extension_schema_version IS NOT NULL)",
            name="ck_agent_run_event_extension_complete",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    thread_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    seq: Mapped[int] = mapped_column(nullable=False)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    content: Mapped[str | None] = mapped_column(String(4000), nullable=True)
    extension_kind: Mapped[str | None] = mapped_column(String(80), nullable=True)
    extension_schema_version: Mapped[int | None] = mapped_column(nullable=True)
    extension_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class IdempotencyKeyRow(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (
        Index(
            "uq_idempotency_keys_user_key",
            "user_id",
            "key",
            unique=True,
        ),
        Index("ix_idempotency_keys_user_run", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    key: Mapped[str] = mapped_column(String(200), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class ProviderUsageRecordRow(Base):
    __tablename__ = "provider_usage_records"
    __table_args__ = (
        Index("ix_provider_usage_user_created", "user_id", "created_at"),
        Index("uq_provider_usage_user_run", "user_id", "run_id", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(80), nullable=False)
    model: Mapped[str] = mapped_column(String(240), nullable=False)
    input_tokens: Mapped[int] = mapped_column(nullable=False)
    output_tokens: Mapped[int] = mapped_column(nullable=False)
    total_tokens: Mapped[int] = mapped_column(nullable=False)
    usage_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
