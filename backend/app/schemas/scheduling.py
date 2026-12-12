from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, Field


class ScheduleMutationRequest(BaseModel):
    expected_row_version: int = Field(ge=1)


ItemT = TypeVar("ItemT")


class SchedulePage(BaseModel, Generic[ItemT]):
    items: list[ItemT]
    next_cursor: str | None = None
