from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    DateTime,
    Index,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class TaskItemRow(TimestampMixin, Base):
    __tablename__ = "task_items"
    __table_args__ = (
        Index(
            "ix_task_items_user_status_due",
            "user_id",
            "status",
            "due_at",
        ),
        Index(
            "uq_task_items_user_run_create_operation",
            "user_id",
            "created_by_run_id",
            "created_operation_key",
            unique=True,
            postgresql_where=text(
                "created_by_run_id IS NOT NULL AND created_operation_key IS NOT NULL"
            ),
        ),
        Index(
            "uq_task_items_user_run_update_operation",
            "user_id",
            "updated_by_run_id",
            "updated_operation_key",
            unique=True,
            postgresql_where=text(
                "updated_by_run_id IS NOT NULL AND updated_operation_key IS NOT NULL"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    row_version: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default="1"
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    reminder: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    created_by_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_operation_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_by_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_operation_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
