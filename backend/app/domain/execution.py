"""Product-neutral outcomes for durable Run execution."""

from __future__ import annotations

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.domain.pending_interaction import PendingInteraction
from app.domain.presentations import PresentationEnvelope


class RunExecutionOutcomeKind(StrEnum):
    completed = "completed"
    needs_interaction = "needs_interaction"


class RunExecutionOutcome(BaseModel):
    kind: RunExecutionOutcomeKind
    result_message: str = Field(min_length=1, max_length=4000)
    presentation: PresentationEnvelope | None = None
    interaction: PendingInteraction | None = None
    interaction_expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_interaction_state(self) -> RunExecutionOutcome:
        has_interaction = self.interaction is not None
        has_expiry = self.interaction_expires_at is not None
        if has_interaction != has_expiry:
            raise ValueError("A pending interaction requires an expiry")
        if self.kind == RunExecutionOutcomeKind.completed and has_interaction:
            raise ValueError("completed outcomes cannot carry an interaction")
        return self


class RunExecutionFailure(BaseModel):
    error_type: str = Field(min_length=1, max_length=240)
    error_message: str = Field(min_length=1, max_length=4000)
    presentation: PresentationEnvelope | None = None
