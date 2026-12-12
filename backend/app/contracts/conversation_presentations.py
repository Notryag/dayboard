"""Typed presentation payloads for Dayboard conversation messages."""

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


def build_dayboard_presentation(
    parts: list[dict], *, suggestions: list[str] | None = None
) -> PresentationEnvelope:
    payload = DayboardPresentationPayload.model_validate(
        {"parts": parts, "suggestions": suggestions}
    )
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


def merge_presentation_parts(
    current: list[dict],
    candidates: list[dict],
) -> bool:
    changed = False
    for part in candidates:
        key = _presentation_entity_key(part)
        if key is None:
            continue
        index = next(
            (
                index
                for index, existing in enumerate(current)
                if _presentation_entity_key(existing) == key
            ),
            None,
        )
        if index is None:
            current.append(part)
            changed = True
        elif current[index] != part:
            current[index] = part
            changed = True
    return changed


def _presentation_entity_key(part: dict) -> tuple[str, str] | None:
    item = part.get("item")
    if not isinstance(item, dict):
        return None
    value = item.get("value")
    kind = item.get("kind")
    item_id = value.get("id") if isinstance(value, dict) else None
    if not isinstance(kind, str) or not isinstance(item_id, str):
        return None
    return kind, item_id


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
