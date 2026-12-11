from __future__ import annotations

from pydantic import BaseModel, Field

from app.domain.runs import AgentRunStatus


class CommandRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ClarificationChoiceRequest(BaseModel):
    state_version: int = Field(ge=1)
    option_key: str = Field(pattern=r"^candidate_[1-9][0-9]*$", max_length=40)


class CommandRunResponse(BaseModel):
    run_id: str
    status: AgentRunStatus = AgentRunStatus.queued
    thread_id: str | None = None
