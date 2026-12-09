from __future__ import annotations

from typing import Annotated
from uuid import UUID

from dayboard.domain.commands import CommandSubmission
from dayboard.domain.errors import (
    ActiveThreadRunError,
    ConversationArchivedError,
    IdempotencyConflictError,
    InteractionConflictError,
)
from dayboard.domain.identity import UserContext
from fastapi import APIRouter, Depends, Header, Request, status

from dayboard.api.auth import get_user_context
from dayboard.api.dependencies import get_command_dispatcher, get_command_service
from dayboard.api.errors import ApiProblem
from dayboard.api.rate_limit import limiter
from dayboard.app.clarifications import ClarificationStateError
from dayboard.app.command_dispatcher import RedisCommandDispatcher
from dayboard.app.command_schemas import CommandRequest, CommandRunResponse
from dayboard.app.commands import CommandService
from dayboard.config import get_settings
from dayboard.domain.interactions import (
    ClarificationChoiceRequest,
)

IdempotencyKey = Annotated[
    str | None, Header(alias="Idempotency-Key", min_length=1, max_length=200)
]


async def _enqueue_submission(
    creation: CommandSubmission,
    user_context: UserContext,
    service: CommandService,
    dispatcher: RedisCommandDispatcher,
) -> CommandRunResponse:
    if creation.created:
        try:
            await dispatcher.enqueue(creation.run_id)
        except Exception as exc:
            await service.fail_command_run(user_context, creation.run_id, exc)
            raise ApiProblem(
                status_code=503,
                code="COMMAND_QUEUE_UNAVAILABLE",
                message="Command queue unavailable",
                details={"run_id": str(creation.run_id)},
            ) from exc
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
    user_context: UserContext = Depends(get_user_context),
    service: CommandService = Depends(get_command_service),
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
    idempotency_key: IdempotencyKey = None,
) -> CommandRunResponse:
    del request
    try:
        creation = await service.create_or_get_command_run(
            user_context,
            body,
            idempotency_key=idempotency_key,
        )
    except IdempotencyConflictError as exc:
        raise ApiProblem(
            status_code=status.HTTP_409_CONFLICT,
            code="IDEMPOTENCY_CONFLICT",
            message=str(exc),
        ) from exc
    except ActiveThreadRunError as exc:
        raise ApiProblem(
            status_code=status.HTTP_409_CONFLICT,
            code="COMMAND_ALREADY_IN_PROGRESS",
            message=str(exc),
        ) from exc
    return await _enqueue_submission(creation, user_context, service, dispatcher)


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
    user_context: UserContext = Depends(get_user_context),
    service: CommandService = Depends(get_command_service),
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
    idempotency_key: IdempotencyKey = None,
) -> CommandRunResponse:
    del request
    try:
        creation = await service.create_or_get_command_run(
            user_context,
            body,
            idempotency_key=idempotency_key,
            thread_id=thread_id,
        )
    except ConversationArchivedError as exc:
        raise ApiProblem(
            status_code=409,
            code="THREAD_ARCHIVED",
            message=str(exc),
        ) from exc
    except LookupError as exc:
        raise ApiProblem(
            status_code=404,
            code="THREAD_NOT_FOUND",
            message="Conversation thread not found",
        ) from exc
    except IdempotencyConflictError as exc:
        raise ApiProblem(
            status_code=409,
            code="IDEMPOTENCY_CONFLICT",
            message=str(exc),
        ) from exc
    except ActiveThreadRunError as exc:
        raise ApiProblem(
            status_code=409,
            code="COMMAND_ALREADY_IN_PROGRESS",
            message=str(exc),
        ) from exc
    return await _enqueue_submission(creation, user_context, service, dispatcher)


@router.post(
    "/api/threads/{thread_id}/clarification-responses",
    response_model=CommandRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit(lambda: get_settings().rate_limit_command)
async def respond_to_clarification(
    request: Request,
    thread_id: UUID,
    body: ClarificationChoiceRequest,
    user_context: UserContext = Depends(get_user_context),
    service: CommandService = Depends(get_command_service),
    dispatcher: RedisCommandDispatcher = Depends(get_command_dispatcher),
    idempotency_key: IdempotencyKey = None,
) -> CommandRunResponse:
    del request
    try:
        creation = await service.create_or_get_clarification_run(
            user_context,
            thread_id=thread_id,
            state_version=body.state_version,
            option_key=body.option_key,
            idempotency_key=idempotency_key,
        )
    except ConversationArchivedError as exc:
        raise ApiProblem(
            status_code=409,
            code="THREAD_ARCHIVED",
            message=str(exc),
        ) from exc
    except LookupError as exc:
        raise ApiProblem(
            status_code=404,
            code="THREAD_NOT_FOUND",
            message="Conversation thread not found",
        ) from exc
    except (
        ClarificationStateError,
        IdempotencyConflictError,
        InteractionConflictError,
        ActiveThreadRunError,
    ) as exc:
        raise ApiProblem(
            status_code=409,
            code="CLARIFICATION_CONFLICT",
            message=str(exc),
        ) from exc

    return await _enqueue_submission(creation, user_context, service, dispatcher)
