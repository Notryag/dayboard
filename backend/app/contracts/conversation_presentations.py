"""Typed Dayboard payloads carried by Platform presentation envelopes."""

from __future__ import annotations

from app.domain.conversations import (
    ConversationMessage,
    ConversationMessagePage,
)
from app.domain.presentations import PresentationEnvelope
from app.schemas.conversations import (
    DAYBOARD_PRESENTATION_KIND,
    DAYBOARD_PRESENTATION_SCHEMA_VERSION,
    DayboardConversationMessage,
    DayboardConversationMessagePage,
    DayboardPresentationEnvelope,
    DayboardPresentationPayload,
)


def build_dayboard_presentation(parts: list[dict]) -> PresentationEnvelope:
    payload = DayboardPresentationPayload.model_validate({"parts": parts})
    return PresentationEnvelope(
        kind=DAYBOARD_PRESENTATION_KIND,
        schema_version=DAYBOARD_PRESENTATION_SCHEMA_VERSION,
        payload=payload.model_dump(mode="json"),
    )


def project_dayboard_presentation(
    presentation: PresentationEnvelope | None,
) -> DayboardPresentationEnvelope | None:
    if (
        presentation is None
        or presentation.kind != DAYBOARD_PRESENTATION_KIND
        or presentation.schema_version != DAYBOARD_PRESENTATION_SCHEMA_VERSION
    ):
        return None
    return DayboardPresentationEnvelope(
        payload=DayboardPresentationPayload.model_validate(presentation.payload)
    )


def dayboard_presentation_parts(presentation: PresentationEnvelope | None) -> list[dict]:
    projected = project_dayboard_presentation(presentation)
    if projected is None:
        return []
    return [part.model_dump(mode="json") for part in projected.payload.parts]


def project_conversation_message(message: ConversationMessage) -> DayboardConversationMessage:
    return DayboardConversationMessage(
        id=message.id,
        thread_id=message.thread_id,
        run_id=message.run_id,
        role=message.role,
        content=message.content,
        presentation=project_dayboard_presentation(message.presentation),
        created_at=message.created_at,
    )


def project_conversation_message_page(
    page: ConversationMessagePage,
) -> DayboardConversationMessagePage:
    return DayboardConversationMessagePage(
        items=[project_conversation_message(message) for message in page.items],
        next_cursor=page.next_cursor,
    )
