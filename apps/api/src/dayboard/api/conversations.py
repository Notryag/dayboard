from __future__ import annotations

from uuid import UUID

from dayboard.domain.conversations import ConversationThread
from dayboard.domain.identity import UserContext
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from dayboard.api.auth import get_user_context
from dayboard.app.clarifications import public_conversation_state
from dayboard.app.conversation_presentations import (
    DayboardConversationMessagePage,
    project_conversation_message_page,
)
from dayboard.composition.http import ConversationDep, ConversationWriteDep
from dayboard.domain.interactions import (
    ClarificationConversationState,
)

router = APIRouter()


class ThreadCreateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=240)


@router.post("/api/threads", response_model=ConversationThread, status_code=status.HTTP_201_CREATED)
async def create_thread(
    body: ThreadCreateRequest,
    conversations: ConversationWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> ConversationThread:
    return await conversations.create_thread(user_context, title=body.title)


@router.put("/api/conversation", response_model=ConversationThread)
async def get_or_create_primary_conversation(
    conversations: ConversationWriteDep,
    user_context: UserContext = Depends(get_user_context),
) -> ConversationThread:
    return await conversations.get_or_create_primary_thread(user_context)


@router.get(
    "/api/threads/{thread_id}/messages",
    response_model=DayboardConversationMessagePage,
)
async def get_thread_messages(
    thread_id: UUID,
    conversations: ConversationDep,
    before: UUID | None = None,
    limit: int = Query(default=30, ge=1, le=100),
    user_context: UserContext = Depends(get_user_context),
) -> DayboardConversationMessagePage:
    page = await conversations.list_message_page(
        user_context,
        thread_id,
        before=before,
        limit=limit,
    )
    return project_conversation_message_page(page)


@router.get(
    "/api/threads/{thread_id}/state",
    response_model=ClarificationConversationState | None,
)
async def get_thread_state(
    thread_id: UUID,
    conversations: ConversationDep,
    user_context: UserContext = Depends(get_user_context),
) -> ClarificationConversationState | None:
    state = await conversations.get_state(user_context, thread_id)
    return public_conversation_state(state)
