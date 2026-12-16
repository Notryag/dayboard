from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, status

from app.api.rate_limit import limiter
from app.core.config import get_settings
from app.dependencies.auth import get_user_context
from app.dependencies.commands import CommandDep
from app.dependencies.resources import get_command_dispatcher
from app.domain.commands import CommandSubmission
from app.domain.identity import UserContext
from app.integrations.redis_command_dispatcher import RedisCommandDispatcher
from app.schemas.commands import CommandRequest, CommandRunResponse

IdempotencyKey = Annotated[
    str | None, Header(alias="Idempotency-Key", min_length=1, max_length=200)
]


def _command_response(creation: CommandSubmission) -> CommandRunResponse:
    return CommandRunResponse(
        run_id=str(creation.run_id),
        status=creation.status,
        thread_id=str(creation.thread_id),
    )


router = APIRouter()


@router.post(
    "/api/command-runs",
    response_model=CommandRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(lambda: get_settings().rate_limit_command)
async def create_command_run(
    request: Request,
    body: CommandRequest,
    service: CommandDep,
    user_context: UserContext = Depends(get_user_context),
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
    idempotency_key: IdempotencyKey = None,
) -> CommandRunResponse:
    del request
    creation = await service.create_or_get_command_run(
        user_context,
        body,
        idempotency_key=idempotency_key,
        enqueue=dispatcher.enqueue,
    )
    return _command_response(creation)


@router.post(
    "/api/threads/{thread_id}/command-runs",
    response_model=CommandRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(lambda: get_settings().rate_limit_command)
async def create_thread_command_run(
    request: Request,
    thread_id: UUID,
    body: CommandRequest,
    service: CommandDep,
    user_context: UserContext = Depends(get_user_context),
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
    idempotency_key: IdempotencyKey = None,
) -> CommandRunResponse:
    del request
    creation = await service.create_or_get_command_run(
        user_context,
        body,
        idempotency_key=idempotency_key,
        enqueue=dispatcher.enqueue,
        thread_id=thread_id,
    )
    return _command_response(creation)


@router.post(
    "/api/conversation/messages",
    response_model=CommandRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(lambda: get_settings().rate_limit_command)
async def send_conversation_message(
    request: Request,
    body: CommandRequest,
    service: CommandDep,
    user_context: UserContext = Depends(get_user_context),
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
    idempotency_key: IdempotencyKey = None,
) -> CommandRunResponse:
    del request
    thread = await service.conversations.get_or_create_primary_thread(user_context)
    creation = await service.create_or_get_command_run(
        user_context,
        body,
        idempotency_key=idempotency_key,
        enqueue=dispatcher.enqueue,
        thread_id=thread.id,
    )
    return _command_response(creation)
