"""Project North results into Dayboard Run outcomes."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from north import ClarificationRequest, RuntimeExecutionResult

from app.agent.clarification_candidates import RunClarificationCandidates
from app.agent.presentation import public_text
from app.contracts.conversation_presentations import build_dayboard_presentation
from app.domain.execution import RunExecutionOutcome, RunExecutionOutcomeKind
from app.domain.interactions import ClarificationPayload
from app.services.clarification_service import ClarificationService, build_clarification_payload


def project_run_result(
    result: RuntimeExecutionResult,
    *,
    run_id: UUID,
    presentation_parts: list[dict[str, Any]],
    clarification_candidates: RunClarificationCandidates | None = None,
) -> RunExecutionOutcome:
    clarification = result.clarification
    if clarification is None:
        return RunExecutionOutcome(
            kind=RunExecutionOutcomeKind.completed,
            result_message=extract_final_message(result.values),
            presentation=build_dayboard_presentation(presentation_parts),
        )

    payload = extract_clarification_payload(clarification, clarification_candidates)
    if payload is None:
        suggestions = (
            list(clarification.options[:10])
            if clarification.response_kind == "single_choice"
            else None
        )
        return RunExecutionOutcome(
            kind=RunExecutionOutcomeKind.needs_interaction,
            result_message=clarification.question,
            presentation=build_dayboard_presentation(presentation_parts, suggestions=suggestions),
        )

    pending = ClarificationService.build_pending(
        run_id=run_id,
        question=clarification.question,
        payload=payload,
    )
    return RunExecutionOutcome(
        kind=RunExecutionOutcomeKind.needs_interaction,
        result_message=clarification.question,
        presentation=build_dayboard_presentation(presentation_parts),
        interaction=pending.interaction,
        interaction_expires_at=pending.expires_at,
    )


def extract_clarification_payload(
    clarification: ClarificationRequest,
    binding: RunClarificationCandidates | None = None,
) -> ClarificationPayload | None:
    if binding is not None and binding.error is not None:
        raise ValueError(binding.error)
    candidates = binding.selected if binding is not None else ()
    if binding is not None and candidates and binding.question != clarification.question:
        raise ValueError("Clarification question does not match the selected candidate set")
    return build_clarification_payload(candidates) if candidates else None


def extract_final_message(result: Any) -> str:
    # Earlier assistant text may describe an intermediate step or a previous turn.
    # Only a final assistant message without pending tool calls can summarize a Run.
    fallback = "本次执行未返回最终说明，请先查看操作结果，核实后再继续，避免重复提交。"
    messages = result.get("messages") if isinstance(result, dict) else None
    if not isinstance(messages, list) or not messages:
        return fallback
    message = messages[-1]
    if isinstance(message, dict):
        kind = message.get("type") or message.get("role")
        content = message.get("content")
        tool_calls = message.get("tool_calls")
        additional = message.get("additional_kwargs") or {}
    else:
        kind = getattr(message, "type", None)
        content = getattr(message, "content", None)
        tool_calls = getattr(message, "tool_calls", None)
        additional = getattr(message, "additional_kwargs", {})
    if kind not in {"ai", "assistant", "AIMessageChunk"} or tool_calls:
        return fallback
    if isinstance(additional, dict) and additional.get("tool_calls"):
        return fallback
    return public_text(content).strip() or fallback
