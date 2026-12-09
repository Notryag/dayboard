from __future__ import annotations

from typing import Literal
from uuid import UUID

import structlog
from dayboard.domain.identity import UserContext
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.api.auth import get_user_context
from dayboard.api.errors import ApiProblem
from dayboard.api.rate_limit import limiter
from dayboard.app.voice import VoiceProviderFailure
from dayboard.app.voice_ports import AudioInput, SpeechToTextProvider
from dayboard.composition.voice import build_voice_service
from dayboard.config import Settings, get_settings
from dayboard.db.session import get_session
from dayboard.domain.voice import VoiceCapabilities, VoiceTranscript
from dayboard.integrations.audio_probe import (
    AudioMetadataProbe,
    AudioProbeUnavailableError,
    InvalidAudioError,
    PyavAudioMetadataProbe,
)

router = APIRouter()
logger = structlog.get_logger(__name__)


SUPPORTED_AUDIO_TYPES = {
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/x-m4a",
    "audio/wav",
    "audio/x-wav",
    "audio/webm",
    "audio/ogg",
}


MIN_AUDIO_DURATION_MS = 500


AUDIO_METADATA_PROBE = PyavAudioMetadataProbe()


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


def get_speech_provider(request: Request) -> SpeechToTextProvider:
    provider = getattr(request.app.state, "speech_provider", None)
    if provider is None:
        raise ApiProblem(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="VOICE_UNAVAILABLE",
            message="Speech recognition is not configured",
        )
    return provider


def get_audio_metadata_probe() -> AudioMetadataProbe:
    return AUDIO_METADATA_PROBE


@router.post("/api/voice/metrics/startup", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(lambda: get_settings().rate_limit_voice)
async def record_voice_startup_metric(
    request: Request,
    body: VoiceStartupMetricRequest,
    user_context: UserContext = Depends(get_user_context),
) -> Response:
    logger.info(
        "dayboard.voice.startup_measured",
        user_id=str(user_context.user_id),
        user_agent=request.headers.get("user-agent", "")[:500],
        **body.model_dump(mode="json"),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/api/voice/transcriptions",
    response_model=VoiceTranscript,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(lambda: get_settings().rate_limit_voice)
async def create_voice_transcription(
    request: Request,
    audio: UploadFile = File(...),
    language: str | None = Form(default="zh"),
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
    provider: SpeechToTextProvider = Depends(get_speech_provider),
    audio_probe: AudioMetadataProbe = Depends(get_audio_metadata_probe),
    settings: Settings = Depends(get_settings),
) -> VoiceTranscript:
    del request
    content_type = (audio.content_type or "").partition(";")[0].strip().lower()
    if content_type not in SUPPORTED_AUDIO_TYPES:
        raise ApiProblem(
            status_code=415,
            code="VOICE_FORMAT_UNSUPPORTED",
            message="Unsupported audio format",
        )
    content = await audio.read(settings.asr_max_upload_bytes + 1)
    await audio.close()
    if not content:
        raise ApiProblem(
            status_code=422,
            code="VOICE_EMPTY",
            message="Audio file is empty",
        )
    if len(content) > settings.asr_max_upload_bytes:
        raise ApiProblem(
            status_code=413,
            code="VOICE_TOO_LARGE",
            message="Audio file is too large",
            details={"max_upload_bytes": settings.asr_max_upload_bytes},
        )
    try:
        metadata = await audio_probe.inspect(content, content_type=content_type)
    except InvalidAudioError as exc:
        raise ApiProblem(
            status_code=422,
            code="VOICE_INVALID_AUDIO",
            message="Audio file could not be read",
        ) from exc
    except AudioProbeUnavailableError as exc:
        raise ApiProblem(
            status_code=503,
            code="VOICE_VALIDATION_UNAVAILABLE",
            message="Audio validation is temporarily unavailable",
        ) from exc
    if metadata.duration_ms < MIN_AUDIO_DURATION_MS:
        raise ApiProblem(
            status_code=422,
            code="VOICE_TOO_SHORT",
            message="Audio recording is too short",
            details={"min_duration_ms": MIN_AUDIO_DURATION_MS},
        )
    if metadata.duration_ms > settings.asr_max_audio_seconds * 1000:
        raise ApiProblem(
            status_code=413,
            code="VOICE_TOO_LONG",
            message="Audio recording is too long",
            details={"max_duration_seconds": settings.asr_max_audio_seconds},
        )
    try:
        return await build_voice_service(session).transcribe(
            user_context,
            provider,
            AudioInput(
                content=content,
                content_type=content_type,
                filename=audio.filename,
                duration_ms=metadata.duration_ms,
            ),
            language=language,
        )
    except VoiceProviderFailure as exc:
        raise ApiProblem(
            status_code=502,
            code="VOICE_TRANSCRIPTION_FAILED",
            message="Speech transcription failed",
        ) from exc


@router.get("/api/voice/capabilities", response_model=VoiceCapabilities)
async def get_voice_capabilities(
    request: Request,
    user_context: UserContext = Depends(get_user_context),
    settings: Settings = Depends(get_settings),
) -> VoiceCapabilities:
    del user_context
    return VoiceCapabilities(
        available=getattr(request.app.state, "speech_provider", None) is not None,
        max_duration_seconds=settings.asr_max_audio_seconds,
        max_upload_bytes=settings.asr_max_upload_bytes,
        supported_content_types=sorted(SUPPORTED_AUDIO_TYPES),
    )


@router.get(
    "/api/voice/transcriptions/{transcript_id}",
    response_model=VoiceTranscript,
)
async def get_voice_transcription(
    transcript_id: UUID,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> VoiceTranscript:
    transcript = await build_voice_service(session).get(
        user_context,
        transcript_id,
    )
    if transcript is None:
        raise HTTPException(status_code=404, detail="Voice transcript not found")
    return transcript
