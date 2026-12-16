"""Conversation persistence use cases."""

from __future__ import annotations

from uuid import UUID

from app.repositories.conversation_repository import (
    ConversationThreadRepository,
)
from app.repositories.run_repository import AgentRunEventRepository
from app.domain.conversations import (
    ConversationMessage,
    ConversationMessagePage,
    ConversationRole,
    ConversationThread,
    ConversationThreadStatus,
)
from app.domain.errors import (
    ConversationArchivedError,
    ConversationNotFoundError,
)
from app.domain.identity import UserContext
from app.domain.presentations import PresentationEnvelope
from app.domain.events import EventExtensionEnvelope
from app.domain.runs import AgentRunEvent


class ConversationService:
    def __init__(
        self,
        *,
        threads: ConversationThreadRepository,
        events: AgentRunEventRepository,
    ) -> None:
        self.threads = threads
        self.events = events

    async def create_thread(
        self,
        context: UserContext,
        *,
        thread_id: UUID | None = None,
        title: str | None = None,
    ) -> ConversationThread:
        return await self.threads.create(context, thread_id=thread_id, title=title)

    async def require_thread(
        self,
        context: UserContext,
        thread_id: UUID,
    ) -> ConversationThread:
        thread = await self.threads.get(context, thread_id)
        if thread is None:
            raise ConversationNotFoundError("Conversation thread not found")
        return thread

    async def require_active_thread(
        self,
        context: UserContext,
        thread_id: UUID,
    ) -> ConversationThread:
        thread = await self.require_thread(context, thread_id)
        if thread.status != ConversationThreadStatus.active:
            raise ConversationArchivedError("Conversation thread is archived")
        return thread

    async def get_or_create_primary_thread(self, context: UserContext) -> ConversationThread:
        return await self.threads.get_or_create_primary(context)

    async def append_message(
        self,
        context: UserContext,
        *,
        thread_id: UUID,
        run_id: UUID,
        role: ConversationRole,
        content: str,
        presentation: PresentationEnvelope | None = None,
    ) -> ConversationMessage:
        event = await self.events.append_message_once(
            context,
            thread_id=thread_id,
            run_id=run_id,
            role=role,
            content=content,
            extension=_presentation_extension(presentation),
        )
        return _message_from_event(event)

    async def list_messages(
        self,
        context: UserContext,
        thread_id: UUID,
    ) -> list[ConversationMessage]:
        await self.require_thread(context, thread_id)
        return [
            _message_from_event(event)
            for event in await self.events.list_messages_for_thread(context, thread_id)
        ]

    async def list_message_page(
        self,
        context: UserContext,
        thread_id: UUID,
        *,
        before: UUID | None,
        limit: int,
    ) -> ConversationMessagePage:
        await self.require_thread(context, thread_id)
        return await self._message_page(context, thread_id, before=before, limit=limit)

    async def primary_page(
        self, context: UserContext, *, before: UUID | None, limit: int
    ) -> tuple[ConversationMessagePage, UUID | None]:
        # Read active first so a Run finishing during pagination can still be followed.
        ids = await self.threads.primary_ids(context)
        if ids is None:
            return ConversationMessagePage(items=[], next_cursor=None), None
        thread_id, active_run_id = ids
        page = await self._message_page(context, thread_id, before=before, limit=limit)
        return page, active_run_id

    async def _message_page(
        self, context: UserContext, thread_id: UUID, *, before: UUID | None, limit: int
    ) -> ConversationMessagePage:
        events, next_cursor = await self.events.list_message_page_for_thread(
            context,
            thread_id,
            before=before,
            limit=limit,
        )
        return ConversationMessagePage(
            items=[_message_from_event(event) for event in events],
            next_cursor=next_cursor,
        )

    async def upsert_assistant_message(
        self,
        context: UserContext,
        *,
        thread_id: UUID,
        run_id: UUID,
        content: str,
        presentation: PresentationEnvelope | None,
    ) -> ConversationMessage:
        return await self.append_message(
            context,
            thread_id=thread_id,
            run_id=run_id,
            role=ConversationRole.assistant,
            content=content,
            presentation=presentation,
        )

    async def get_assistant_message_for_run(
        self,
        context: UserContext,
        run_id: UUID,
    ) -> ConversationMessage | None:
        event = await self.events.get_message_for_run(context, run_id, ConversationRole.assistant)
        return _message_from_event(event) if event is not None else None

    async def get_execution_input_for_run(
        self,
        context: UserContext,
        run_id: UUID,
    ) -> str | None:
        event = await self.events.get_execution_input_for_run(context, run_id)
        if event is None:
            return None
        if event.event_type == "agent.input":
            return event.content
        return _message_from_event(event).content

    async def update_summary(
        self,
        context: UserContext,
        thread_id: UUID,
        summary: str,
    ) -> ConversationThread:
        thread = await self.threads.update_summary(context, thread_id, summary)
        if thread is None:
            raise ConversationNotFoundError("Conversation thread not found")
        return thread


def _presentation_extension(
    presentation: PresentationEnvelope | None,
) -> EventExtensionEnvelope | None:
    if presentation is None:
        return None
    return EventExtensionEnvelope(
        kind=presentation.kind,
        schema_version=presentation.schema_version,
        payload=presentation.payload,
    )


def _message_from_event(event: AgentRunEvent) -> ConversationMessage:
    role = {
        "message.human": ConversationRole.user,
        "message.ai": ConversationRole.assistant,
    }.get(event.event_type)
    if role is None or event.category.value != "message" or event.content is None:
        raise ValueError(f"Event {event.id} is not a displayable conversation message")
    presentation = None
    if event.extension is not None:
        presentation = PresentationEnvelope(
            kind=event.extension.kind,
            schema_version=event.extension.schema_version,
            payload=event.extension.payload,
        )
    return ConversationMessage(
        id=event.id,
        thread_id=event.thread_id,
        run_id=event.run_id,
        role=role,
        content=event.content,
        presentation=presentation,
        created_at=event.created_at,
    )
