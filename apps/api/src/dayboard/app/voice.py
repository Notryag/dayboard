from __future__ import annotations

import asyncio
from dataclasses import replace
from uuid import UUID

from dayboard.domain.identity import UserContext

from dayboard.app.voice_ports import (
    AudioInput,
    AudioMetadataProbe,
    SpeechToTextProvider,
    TranscriptionError,
)
from dayboard.db.voice_repositories import VoiceTranscriptRepository
from dayboard.domain.voice import VoiceTranscript

MIN_AUDIO_DURATION_MS = 500


class VoiceAudioTooShortError(ValueError):
    pass


class VoiceAudioTooLongError(ValueError):
    pass


class VoiceTranscriptTransitionError(RuntimeError):
    """The persisted transcript could not make its expected lifecycle transition."""


class VoiceProviderFailure(RuntimeError):
    """The external speech provider failed after the failure state was persisted."""


class VoiceTranscriptionService:
    def __init__(self, transcripts: VoiceTranscriptRepository) -> None:
        self.transcripts = transcripts

    async def get_transcription(
        self, context: UserContext, transcript_id: UUID
    ) -> VoiceTranscript | None:
        return await self.transcripts.get(context, transcript_id)

    async def transcribe_upload(
        self,
        context: UserContext,
        provider: SpeechToTextProvider,
        audio: AudioInput,
        *,
        probe: AudioMetadataProbe,
        max_duration_seconds: int,
        language: str | None,
    ) -> VoiceTranscript:
        metadata = await probe.inspect(audio.content, content_type=audio.content_type)
        if metadata.duration_ms < MIN_AUDIO_DURATION_MS:
            raise VoiceAudioTooShortError("Audio recording is too short")
        if metadata.duration_ms > max_duration_seconds * 1000:
            raise VoiceAudioTooLongError("Audio recording is too long")
        return await self.transcribe(
            context,
            provider,
            replace(audio, duration_ms=metadata.duration_ms),
            language=language,
        )

    async def _persist_failure(
        self,
        context: UserContext,
        transcript_id: UUID,
        message: str,
    ) -> None:
        failed = await self.transcripts.fail_processing(
            context,
            transcript_id,
            message,
        )
        if failed is None:
            raise VoiceTranscriptTransitionError(
                "Voice transcript was not processing when the provider failed"
            )

    async def transcribe(
        self,
        context: UserContext,
        provider: SpeechToTextProvider,
        audio: AudioInput,
        *,
        language: str | None = None,
        vocabulary: list[str] | None = None,
    ) -> VoiceTranscript:
        processing = await self.transcripts.create(
            context,
            filename=audio.filename,
            content_type=audio.content_type,
            audio_size_bytes=len(audio.content),
        )

        try:
            result = await provider.transcribe(
                audio,
                language=language,
                vocabulary=vocabulary,
            )
        except asyncio.CancelledError:
            await self._persist_failure(
                context,
                processing.id,
                "Speech transcription was cancelled",
            )
            raise
        except Exception as exc:
            safe_message = (
                str(exc) or "Speech transcription failed"
                if isinstance(exc, TranscriptionError)
                else "Unexpected speech provider failure"
            )
            await self._persist_failure(context, processing.id, safe_message)
            raise VoiceProviderFailure("Speech transcription failed") from exc

        if result.duration_ms is None and audio.duration_ms is not None:
            result = result.model_copy(update={"duration_ms": audio.duration_ms})
        completed = await self.transcripts.complete_processing(context, processing.id, result)
        if completed is None:
            raise VoiceTranscriptTransitionError(
                "Voice transcript was not processing when the provider completed"
            )
        return completed
