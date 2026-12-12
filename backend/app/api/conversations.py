from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.contracts.conversation_presentations import (
    project_conversation_message_page,
)
from app.dependencies.auth import get_user_context
from app.dependencies.conversation_and_runs import ConversationDep
from app.dependencies.session import commit_on_success
from app.domain.conversations import ConversationThread
from app.domain.identity import UserContext
from app.domain.interactions import (
    ClarificationConversationState,
)
from app.schemas.conversations import DayboardConversationMessagePage, ThreadCreateRequest
from app.services.clarification_service import public_conversation_state

router = APIRouter()


@router.post(
    "/api/threads",
    response_model=ConversationThread,
    status_code=status.HTTP_201_CREATED,
    dependencies=[commit_on_success],
)
async def create_thread(
    body: ThreadCreateRequest,
    conversations: ConversationDep,
    user_context: UserContext = Depends(get_user_context),
) -> ConversationThread:
    return await conversations.create_thread(user_context, title=body.title)


@router.put(
    "/api/conversation", response_model=ConversationThread, dependencies=[commit_on_success]
)
async def get_or_create_primary_conversation(
    conversations: ConversationDep,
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
