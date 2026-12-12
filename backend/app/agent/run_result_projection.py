"""Project North results into Dayboard Run outcomes."""

from __future__ import annotations

from typing import Any

from north import RuntimeExecutionResult

from app.agent.presentation import public_text
from app.contracts.conversation_presentations import build_dayboard_presentation
from app.domain.execution import RunExecutionOutcome, RunExecutionOutcomeKind


def project_run_result(
    result: RuntimeExecutionResult,
    *,
    presentation_parts: list[dict[str, Any]],
) -> RunExecutionOutcome:
    clarification = result.clarification
    if clarification is None:
        return RunExecutionOutcome(
            kind=RunExecutionOutcomeKind.completed,
            result_message=extract_final_message(result.values),
            presentation=build_dayboard_presentation(presentation_parts),
        )

    suggestions = None
    if clarification.response_kind == "single_choice":
        suggestions = list(
            dict.fromkeys(
                label.strip() for label in clarification.options if 0 < len(label.strip()) <= 240
            )
        )[:10]
    return RunExecutionOutcome(
        kind=RunExecutionOutcomeKind.needs_interaction,
        result_message=clarification.question,
        presentation=build_dayboard_presentation(presentation_parts, suggestions=suggestions),
    )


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
