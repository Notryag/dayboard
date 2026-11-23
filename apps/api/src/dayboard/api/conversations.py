from __future__ import annotations

from uuid import UUID

from agent_platform.core import ConversationThread, UserContext
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.api.auth import get_user_context
from dayboard.api.errors import ApiProblem
from dayboard.app.clarifications import public_conversation_state
from dayboard.app.conversation_presentations import (
    DayboardConversationMessagePage,
    project_conversation_message_page,
)
from dayboard.composition.platform import (
    build_conversation_service,
    build_platform_services,
)
from dayboard.db.session import get_session
from dayboard.domain.interactions import (
    ClarificationConversationState,
)

router = APIRouter()


class ThreadCreateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)


@router.post("/api/threads", response_model=ConversationThread, status_code=status.HTTP_201_CREATED)
async def create_thread(
    body: ThreadCreateRequest,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> ConversationThread:
    platform = build_platform_services(session)
    thread = await platform.conversations.create_thread(
        user_context,
        title=body.title,
    )
    await platform.unit_of_work.commit()
    return thread


@router.put("/api/conversation", response_model=ConversationThread)
async def get_or_create_primary_conversation(
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> ConversationThread:
    platform = build_platform_services(session)
    thread = await platform.conversations.get_or_create_primary_thread(user_context)
    await platform.unit_of_work.commit()
    return thread


@router.get(
    "/api/threads/{thread_id}/messages",
    response_model=DayboardConversationMessagePage,
)
async def get_thread_messages(
    thread_id: UUID,
    before: UUID | None = None,
    limit: int = Query(default=30, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> DayboardConversationMessagePage:
    try:
        return project_conversation_message_page(
            await build_conversation_service(session).list_message_page(
                user_context,
                thread_id,
                before=before,
                limit=limit,
            )
        )
    except LookupError as exc:
        raise ApiProblem(
            status_code=404,
            code="THREAD_NOT_FOUND",
            message="Conversation thread not found",
        ) from exc


@router.get(
    "/api/threads/{thread_id}/state",
    response_model=ClarificationConversationState | None,
)
async def get_thread_state(
    thread_id: UUID,
    session: AsyncSession = Depends(get_session),
    user_context: UserContext = Depends(get_user_context),
) -> ClarificationConversationState | None:
    try:
        state = await build_conversation_service(session).get_state(user_context, thread_id)
        return public_conversation_state(state)
    except LookupError as exc:
        raise ApiProblem(
            status_code=404,
            code="THREAD_NOT_FOUND",
            message="Conversation thread not found",
        ) from exc
