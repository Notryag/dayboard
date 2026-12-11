"""FastAPI dependencies for application resources."""

from fastapi import Request
from north.runtime import StreamBridge
from dayboard.integrations.redis_command_dispatcher import RedisCommandDispatcher


def get_command_dispatcher(request: Request) -> RedisCommandDispatcher:
    return request.app.state.command_dispatcher


def get_stream_bridge(request: Request) -> StreamBridge:
    return request.app.state.stream_bridge
