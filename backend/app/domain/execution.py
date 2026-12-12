"""Product-neutral outcomes for durable Run execution."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

from app.domain.presentations import PresentationEnvelope


class RunExecutionOutcomeKind(StrEnum):
    completed = "completed"
    needs_interaction = "needs_interaction"


class RunExecutionOutcome(BaseModel):
    kind: RunExecutionOutcomeKind
    result_message: str = Field(min_length=1, max_length=4000)
    presentation: PresentationEnvelope | None = None


class RunExecutionFailure(BaseModel):
    error_type: str = Field(min_length=1, max_length=240)
    error_message: str = Field(min_length=1, max_length=4000)
    presentation: PresentationEnvelope | None = None
