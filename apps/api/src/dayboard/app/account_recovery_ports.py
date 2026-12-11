"""Security contracts for account recovery use cases."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class PasswordResetRecipient:
    user_id: UUID
    email: str


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...


class PasswordResetMailer(Protocol):
    async def send_password_reset(
        self,
        *,
        recipient: str,
        reset_url: str,
        expires_minutes: int,
    ) -> None: ...
