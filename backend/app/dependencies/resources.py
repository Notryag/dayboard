"""FastAPI dependencies for application resources."""

from fastapi import Request, status
from north.runtime import StreamBridge

from app.api.errors import ApiProblem
from app.contracts.voice_ports import SpeechToTextProvider
from app.integrations.redis_command_dispatcher import RedisCommandDispatcher


def get_command_dispatcher(request: Request) -> RedisCommandDispatcher:
    return request.app.state.command_dispatcher


def get_stream_bridge(request: Request) -> StreamBridge:
    return request.app.state.stream_bridge


def get_speech_provider(request: Request) -> SpeechToTextProvider:
    provider = getattr(request.app.state, "speech_provider", None)
    if provider is None:
        raise ApiProblem(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="VOICE_UNAVAILABLE",
            message="Speech recognition is not configured",
        )
    return provider
