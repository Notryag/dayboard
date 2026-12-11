from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.domain.identity import UserContext

from dayboard.app.voice_ports import AudioInput, SpeechTranscriptionResult
from dayboard.app.voice import VoiceTranscriptionService
from dayboard.db.models import VoiceTranscriptRow
from dayboard.db.session import SessionLocal
from dayboard.db.voice_repositories import VoiceTranscriptRepository
from dayboard.domain.voice import VoiceTranscriptStatus


async def test_voice_processing_is_visible_during_external_provider_call(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    observed_status: VoiceTranscriptStatus | None = None

    class ObservingProvider:
        name = "observer"

        async def transcribe(self, audio, *, language=None, vocabulary=None):
            nonlocal observed_status
            del audio, vocabulary
            async with SessionLocal() as observation_session:
                visible = await observation_session.scalar(
                    select(VoiceTranscriptRow).where(
                        VoiceTranscriptRow.user_id == user_context.user_id
                    )
                )
                assert visible is not None
                observed_status = VoiceTranscriptStatus(visible.status)
            return SpeechTranscriptionResult(
                text="测试语音",
                provider=self.name,
                model="observer-model",
                language=language,
            )

    store = VoiceTranscriptRepository(db_session)
    service = VoiceTranscriptionService(store)
    completed = await service.transcribe(
        user_context,
        ObservingProvider(),
        AudioInput(content=b"audio", content_type="audio/webm"),
    )

    assert observed_status is VoiceTranscriptStatus.processing
    persisted = await store.get(user_context, completed.id)
    assert persisted is not None and persisted.status is VoiceTranscriptStatus.completed


async def test_voice_repository_transitions_fail_closed_across_owners(
    db_session: AsyncSession,
    user_context: UserContext,
) -> None:
    store = VoiceTranscriptRepository(db_session)
    created = await store.create(
        user_context,
        filename=None,
        content_type="audio/webm",
        audio_size_bytes=5,
    )
    other_context = UserContext(
        user_id=uuid4(),
        timezone=user_context.timezone,
        locale=user_context.locale,
    )
    result = SpeechTranscriptionResult(
        text="不应写入",
        provider="fake",
        model="fake-model",
    )

    assert await store.get(other_context, created.id) is None
    assert (
        await store.complete_processing(
            other_context,
            created.id,
            result,
        )
        is None
    )
    persisted = await store.get(user_context, created.id)
    assert persisted is not None
    assert persisted.status is VoiceTranscriptStatus.processing
