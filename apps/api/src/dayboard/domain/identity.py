"""Trusted user context shared by application capabilities."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class UserContext:
    user_id: UUID
    timezone: str
    locale: str


@dataclass(frozen=True, slots=True)
class AccountIdentity:
    user_id: UUID
    username: str
    email: str | None
    display_name: str | None
    timezone: str
    locale: str
