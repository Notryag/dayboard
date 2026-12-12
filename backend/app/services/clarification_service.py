"""Dayboard scheduling clarification policy and presentation."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from app.domain.conversations import ConversationState
from app.domain.identity import UserContext
from app.domain.interactions import (
    CLARIFICATION_INTERACTION_TYPE,
    CLARIFICATION_SCHEMA_VERSION,
    CalendarEntryChoiceCandidate,
    CalendarEntryChoiceOption,
    CalendarEntryChoicePresentation,
    ClarificationConversationState,
    ClarificationInteractionView,
    ClarificationPayload,
    ClarificationPublicPayload,
    SuggestedChoiceCandidate,
    SuggestedChoiceOption,
    SuggestedChoicePresentation,
    TaskItemChoiceCandidate,
    TaskItemChoiceOption,
    TaskItemChoicePresentation,
)
from app.domain.pending_interaction import PendingInteraction
from app.services.conversation_service import ConversationService


class ClarificationStateError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ResolvedClarificationChoice:
    agent_message: str
    display_message: str


@dataclass(frozen=True, slots=True)
class PendingClarification:
    interaction: PendingInteraction
    expires_at: datetime


def build_clarification_payload(
    candidates: Sequence[CalendarEntryChoiceCandidate | TaskItemChoiceCandidate],
    options: Sequence[str],
) -> ClarificationPayload:
    if not candidates:
        if not options:
            return ClarificationPayload(response_kind="free_text")
        choices = [
            SuggestedChoiceCandidate(key=f"candidate_{index}", value=option, label=option)
            for index, option in enumerate(options[:10], start=1)
        ]
        return ClarificationPayload(
            response_kind="single_choice",
            candidates=choices,
            presentation=SuggestedChoicePresentation(
                options=[
                    SuggestedChoiceOption(key=choice.key, label=choice.label) for choice in choices
                ]
            ),
        )
    if isinstance(candidates[0], TaskItemChoiceCandidate):
        return ClarificationPayload(
            response_kind="task_choice",
            candidates=list(candidates),
            presentation=TaskItemChoicePresentation(
                options=[
                    TaskItemChoiceOption.model_validate(candidate.model_dump())
                    for candidate in candidates
                ]
            ),
        )
    return ClarificationPayload(
        response_kind="calendar_choice",
        candidates=list(candidates),
        presentation=CalendarEntryChoicePresentation(
            options=[
                CalendarEntryChoiceOption.model_validate(
                    candidate.model_dump(exclude={"kind", "id", "row_version", "status"})
                )
                for candidate in candidates
            ]
        ),
    )


def public_conversation_state(
    state: ConversationState | None,
) -> ClarificationConversationState | None:
    if state is None or state.interaction is None:
        return None
    interaction = state.interaction
    if (
        interaction.interaction_type != CLARIFICATION_INTERACTION_TYPE
        or interaction.schema_version != CLARIFICATION_SCHEMA_VERSION
    ):
        return None
    if state.expires_at is None:
        raise RuntimeError("Active clarification is missing its expiry")
    if state.expires_at <= datetime.now(UTC):
        return None
    payload = ClarificationPayload.model_validate(interaction.payload)
    return ClarificationConversationState(
        thread_id=state.thread_id,
        interaction=ClarificationInteractionView(
            source_run_id=interaction.source_run_id,
            prompt=interaction.prompt,
            payload=ClarificationPublicPayload(presentation=payload.presentation),
        ),
        version=state.version,
        expires_at=state.expires_at,
        updated_at=state.updated_at,
    )


class ClarificationService:
    def __init__(self, conversations: ConversationService) -> None:
        self.conversations = conversations

    async def set_pending(
        self,
        context: UserContext,
        *,
        thread_id: UUID,
        run_id: UUID,
        question: str,
        payload: ClarificationPayload,
    ) -> ConversationState:
        pending = self.build_pending(
            run_id=run_id,
            question=question,
            payload=payload,
        )
        return await self.conversations.set_interaction(
            context,
            thread_id=thread_id,
            interaction=pending.interaction,
            expires_at=pending.expires_at,
        )

    @staticmethod
    def build_pending(
        *,
        run_id: UUID,
        question: str,
        payload: ClarificationPayload,
        now: datetime | None = None,
    ) -> PendingClarification:
        return PendingClarification(
            interaction=PendingInteraction(
                interaction_type=CLARIFICATION_INTERACTION_TYPE,
                schema_version=CLARIFICATION_SCHEMA_VERSION,
                source_run_id=run_id,
                prompt=question,
                payload=payload.model_dump(mode="json", exclude_none=True),
            ),
            expires_at=(now or datetime.now(UTC)) + timedelta(days=7),
        )

    async def resolve_choice(
        self,
        context: UserContext,
        *,
        thread_id: UUID,
        state_version: int,
        option_key: str,
    ) -> ResolvedClarificationChoice:
        state = await self.conversations.get_state(context, thread_id)
        now = datetime.now(UTC)
        if (
            state is None
            or state.interaction is None
            or state.interaction.interaction_type != CLARIFICATION_INTERACTION_TYPE
            or state.interaction.schema_version != CLARIFICATION_SCHEMA_VERSION
        ):
            raise ClarificationStateError("This clarification is no longer active")
        if state.version != state_version:
            raise ClarificationStateError(
                "This clarification has changed; refresh and choose again"
            )
        if state.expires_at is None or state.expires_at <= now:
            raise ClarificationStateError("This clarification has expired")

        payload = ClarificationPayload.model_validate(state.interaction.payload)
        if payload.response_kind == "free_text":
            raise ClarificationStateError("This clarification does not accept a choice")
        selected = next(
            (candidate for candidate in payload.candidates if candidate.key == option_key),
            None,
        )
        if selected is None:
            raise ClarificationStateError("The selected option is not available")

        if isinstance(selected, SuggestedChoiceCandidate):
            return ResolvedClarificationChoice(
                agent_message=(
                    "The user selected this server-validated answer for the pending "
                    f"clarification: {json.dumps(selected.value, ensure_ascii=False)}. "
                    "Continue the previous request using this answer."
                ),
                display_message=f"选择“{selected.label}”",
            )

        if isinstance(selected, TaskItemChoiceCandidate):
            model_candidate = {
                "id": str(selected.id),
                "row_version": selected.row_version,
                "title": selected.title,
                "status": selected.status.value,
            }
            return ResolvedClarificationChoice(
                agent_message=(
                    "The user selected this server-validated task candidate for the pending "
                    f"clarification: {json.dumps(model_candidate, ensure_ascii=False)}. "
                    "Continue the previous request using this exact candidate."
                ),
                display_message=f"选择“{selected.title}”",
            )

        if not isinstance(selected, CalendarEntryChoiceCandidate):
            raise ClarificationStateError("The selected option is invalid")
        model_candidate = {
            "id": str(selected.id),
            "row_version": selected.row_version,
            "title": selected.title,
            "timing_kind": selected.timing_kind.value,
            "status": selected.status,
        }
        if selected.scheduled_date is not None:
            model_candidate["scheduled_date"] = selected.scheduled_date.isoformat()
        for value, target_key in (
            (selected.start_time, "local_start"),
            (selected.end_time, "local_end"),
        ):
            if value is not None:
                model_candidate[target_key] = (
                    value.astimezone(ZoneInfo(context.timezone))
                    .replace(tzinfo=None)
                    .isoformat(timespec="minutes")
                )

        display_message = f"选择“{selected.title}”"
        if selected.start_time is not None:
            display_time = selected.start_time.astimezone(ZoneInfo(selected.timezone)).strftime(
                "%m月%d日 %H:%M"
            )
            display_message = f"选择“{selected.title} · {display_time}”"
        elif selected.scheduled_date is not None:
            display_message = f"选择“{selected.title} · {selected.scheduled_date} · 随时”"
        agent_message = (
            "The user selected this server-validated calendar candidate for the pending "
            f"clarification: {json.dumps(model_candidate, ensure_ascii=False)}. "
            "Continue the previous request using this exact candidate."
        )
        return ResolvedClarificationChoice(
            agent_message=agent_message,
            display_message=display_message,
        )
