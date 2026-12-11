from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    Index,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ReminderDeliveryRow(TimestampMixin, Base):
    __tablename__ = "reminder_deliveries"
    __table_args__ = (
        Index(
            "uq_reminder_deliveries_active_source_channel",
            "user_id",
            "source_type",
            "source_id",
            "channel",
            unique=True,
            postgresql_where=text("status IN ('pending', 'processing') AND deleted_at IS NULL"),
        ),
        Index(
            "ix_reminder_deliveries_due",
            "status",
            "next_attempt_at",
            "scheduled_for",
        ),
        Index(
            "ix_reminder_deliveries_user_created",
            "user_id",
            "created_at",
        ),
        Index(
            "ix_reminder_deliveries_user_unread",
            "user_id",
            "read_at",
            postgresql_where=text("status = 'delivered' AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="in_app")
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    attempt_count: Mapped[int] = mapped_column(nullable=False, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(240), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
