from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import structlog
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.domain.errors import (
    ActiveThreadRunError,
    ConversationArchivedError,
    ConversationNotFoundError,
    IdempotencyConflictError,
    IdentifierAlreadyRegisteredError,
    RunNotFoundError,
    ScheduleItemConflictError,
)
from app.schemas.errors import ApiErrorBody, ApiErrorResponse
from app.services.auth_service import (
    AuthenticationRequiredError,
    InvalidCredentialsError,
    InvalidEvalIdentityError,
    InvalidEvalTokenError,
)
from app.services.calendar_service import CalendarEntryNotFoundError
from app.services.command_service import CommandQueueUnavailableError
from app.services.reminder_service import ReminderNotFoundError, ReminderStateConflictError
from app.services.schedule_queries import InvalidScheduleCursor, InvalidScheduleRange
from app.services.task_service import TaskItemNotFoundError

logger = structlog.get_logger(__name__)

AUTH_ERRORS: dict[type[Exception], tuple[int, str, str]] = {
    AuthenticationRequiredError: (401, "AUTHENTICATION_REQUIRED", "Authentication required"),
    IdentifierAlreadyRegisteredError: (
        409,
        "IDENTIFIER_ALREADY_REGISTERED",
        "Username or email is already registered",
    ),
    InvalidCredentialsError: (401, "INVALID_CREDENTIALS", "Invalid credentials"),
    InvalidEvalIdentityError: (401, "INVALID_EVAL_IDENTITY", "Eval identity is unavailable"),
    InvalidEvalTokenError: (401, "INVALID_EVAL_TOKEN", "Invalid Eval token"),
}

SERVICE_ERRORS: dict[type[Exception], tuple[int, str]] = {
    ActiveThreadRunError: (409, "COMMAND_ALREADY_IN_PROGRESS"),
    IdempotencyConflictError: (409, "IDEMPOTENCY_CONFLICT"),
    CalendarEntryNotFoundError: (404, "CALENDAR_ENTRY_NOT_FOUND"),
    TaskItemNotFoundError: (404, "TASK_ITEM_NOT_FOUND"),
    ScheduleItemConflictError: (409, "SCHEDULE_ITEM_CONFLICT"),
    RunNotFoundError: (404, "RUN_NOT_FOUND"),
    ReminderNotFoundError: (404, "REMINDER_NOT_FOUND"),
    ReminderStateConflictError: (409, "REMINDER_STATE_CONFLICT"),
    InvalidScheduleCursor: (422, "HTTP_422"),
    InvalidScheduleRange: (422, "HTTP_422"),
}


class ApiProblem(HTTPException):
    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=message, headers=headers)
        self.code = code
        self.message = message
        self.details = details


def _request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unavailable")


def _response(
    request: Request,
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | list[Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ApiErrorResponse(
        error=ApiErrorBody(
            code=code,
            message=message,
            request_id=_request_id(request),
            details=details,
        )
    )
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(mode="json"),
        headers=headers,
    )


async def api_problem_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiProblem)
    return _response(
        request,
        status_code=exc.status_code,
        code=exc.code,
        message=exc.message,
        details=exc.details,
        headers=exc.headers,
    )


async def auth_error_handler(request: Request, exc: Exception) -> JSONResponse:
    status_code, code, message = AUTH_ERRORS[type(exc)]
    return _response(request, status_code=status_code, code=code, message=message)


async def service_error_handler(request: Request, exc: Exception) -> JSONResponse:
    status_code, code = SERVICE_ERRORS[type(exc)]
    return _response(request, status_code=status_code, code=code, message=str(exc))


async def command_queue_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, CommandQueueUnavailableError)
    return _response(
        request,
        status_code=503,
        code="COMMAND_QUEUE_UNAVAILABLE",
        message=str(exc),
        details={"run_id": str(exc.run_id)},
    )


async def conversation_not_found_handler(request: Request, _: Exception) -> JSONResponse:
    return _response(
        request,
        status_code=status.HTTP_404_NOT_FOUND,
        code="THREAD_NOT_FOUND",
        message="Conversation thread not found",
    )


async def conversation_archived_handler(request: Request, _: Exception) -> JSONResponse:
    return _response(
        request,
        status_code=status.HTTP_409_CONFLICT,
        code="THREAD_ARCHIVED",
        message="Conversation thread is archived",
    )


async def http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    details = exc.detail if isinstance(exc.detail, dict) else None
    message = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return _response(
        request,
        status_code=exc.status_code,
        code=f"HTTP_{exc.status_code}",
        message=message,
        details=details,
        headers=exc.headers,
    )


async def validation_exception_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    return _response(
        request,
        status_code=422,
        code="VALIDATION_ERROR",
        message="Request validation failed",
        details=jsonable_encoder(exc.errors()),
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "dayboard.http.unhandled_exception",
        error_type=type(exc).__name__,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return _response(
        request,
        status_code=500,
        code="INTERNAL_SERVER_ERROR",
        message="An unexpected error occurred",
    )


def configure_error_handling(app: FastAPI) -> None:
    app.add_exception_handler(ApiProblem, api_problem_handler)
    for error_type in AUTH_ERRORS:
        app.add_exception_handler(error_type, auth_error_handler)
    for error_type in SERVICE_ERRORS:
        app.add_exception_handler(error_type, service_error_handler)
    app.add_exception_handler(CommandQueueUnavailableError, command_queue_error_handler)
    app.add_exception_handler(ConversationNotFoundError, conversation_not_found_handler)
    app.add_exception_handler(ConversationArchivedError, conversation_archived_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
