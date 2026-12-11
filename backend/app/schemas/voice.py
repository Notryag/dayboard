from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class VoiceCapabilities(BaseModel):
    available: bool
    max_duration_seconds: int
    max_upload_bytes: int
    supported_content_types: list[str]


class VoiceStartupMetricRequest(BaseModel):
    schema_version: Literal[1] = 1
    measurement_id: UUID
    release: str = Field(min_length=1, max_length=64)
    outcome: Literal["recording", "cancelled", "failed"]
    press_to_request_ms: float = Field(ge=0, le=120_000)
    get_user_media_ms: float | None = Field(default=None, ge=0, le=120_000)
    stream_to_recorder_ready_ms: float | None = Field(default=None, ge=0, le=120_000)
    recorder_start_call_ms: float | None = Field(default=None, ge=0, le=120_000)
    press_to_recording_ms: float | None = Field(default=None, ge=0, le=120_000)
    press_to_cancel_ms: float | None = Field(default=None, ge=0, le=120_000)
    error_name: str | None = Field(default=None, max_length=80)
