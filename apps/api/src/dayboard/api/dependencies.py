"""FastAPI-only dependency composition."""

from fastapi import Depends, Request
from north.runtime import StreamBridge
from dayboard.app.command_dispatcher import RedisCommandDispatcher
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.app.commands import CommandService
from dayboard.composition.commands import build_command_service
from dayboard.db.session import get_session


def get_command_service(session: AsyncSession = Depends(get_session)) -> CommandService:
    return build_command_service(session)


def get_command_dispatcher(request: Request) -> RedisCommandDispatcher:
    return request.app.state.command_dispatcher


def get_stream_bridge(request: Request) -> StreamBridge:
    return request.app.state.stream_bridge
