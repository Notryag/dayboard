from typing import Annotated

from fastapi import Depends

from app.dependencies.session import SessionDep
from app.integrations.audio_probe import PyavAudioMetadataProbe
from app.repositories.voice_repository import VoiceTranscriptRepository
from app.services.voice_service import VoiceTranscriptionService

AUDIO_METADATA_PROBE = PyavAudioMetadataProbe()


def _voice(session: SessionDep) -> VoiceTranscriptionService:
    return VoiceTranscriptionService(VoiceTranscriptRepository(session))


VoiceDep = Annotated[VoiceTranscriptionService, Depends(_voice)]
