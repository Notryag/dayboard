from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from hashlib import sha256
from typing import cast
from uuid import UUID

from north import AgentPlugin, AppConfig, build_agent
from north import CompactionHook
from sqlalchemy.ext.asyncio import AsyncSession

from dayboard.agent.plugins import build_dayboard_plugins
from dayboard.agent.clarification_candidates import RunClarificationCandidates
from dayboard.agent.prompts import (
    DAYBOARD_SUMMARY_PROMPT,
    build_dayboard_system_prompt,
    build_runtime_scheduling_context,
)
from dayboard.agent.tools import build_scheduling_tools
from dayboard.config import Settings, get_settings
from dayboard.domain.identity import UserContext
from dayboard.app.run_unit_of_work import PlatformUnitOfWork


TRUSTED_TOOL_CONTEXT_FIELDS = frozenset(
    {
        "user_id",
        "timezone",
        "locale",
        "run_id",
        "thread_id",
        "request_id",
        "permissions",
    }
)
PROMPT_CACHE_KEY_VERSION = "dayboard-scheduling-v1"
PROMPT_CACHE_KEY_SHARDS = 32


def _model_headers(
    settings: Settings,
    context: UserContext | None,
    run_id: UUID | None,
) -> dict[str, str]:
    canary_selected = context is not None and context.user_id in settings.northgate_canary_users
    if not settings.northgate_metadata_enabled and not canary_selected:
        return {}
    if context is None or run_id is None:
        raise ValueError("Northgate metadata requires trusted user context and run ID")
    metadata = {
        "user_id": str(context.user_id),
        "run_id": str(run_id),
    }
    return {"Northgate-Metadata": json.dumps(metadata, separators=(",", ":"))}


def _model_options(
    settings: Settings,
    context: UserContext | None,
) -> dict[str, object]:
    options: dict[str, object] = {
        "max_tokens": settings.agent_max_output_tokens,
        # Each provider attempt must pass RunModelBudget; do not retry below it.
        "max_retries": 0,
    }
    if context is not None and settings.agent_model_name.startswith("openai:"):
        identity = str(context.user_id).encode()
        shard = int.from_bytes(sha256(identity).digest()[:2], "big") % PROMPT_CACHE_KEY_SHARDS
        options["model_kwargs"] = {"prompt_cache_key": f"{PROMPT_CACHE_KEY_VERSION}-{shard:02d}"}

    if context is not None and context.user_id in settings.northgate_canary_users:
        if settings.northgate_base_url is None or settings.northgate_application_key is None:
            raise ValueError("Northgate canary connection is incomplete")
        options.update(
            {
                "base_url": settings.northgate_base_url,
                "api_key": settings.northgate_application_key,
            }
        )
    return options


def _validate_model_visible_tool_fields(tools: list) -> None:
    for tool in tools:
        fields = set(getattr(tool, "args", {}) or {})
        exposed = sorted(fields & TRUSTED_TOOL_CONTEXT_FIELDS)
        if exposed:
            name = getattr(tool, "name", type(tool).__name__)
            raise ValueError(
                f"Tool {name!r} exposes trusted server context to the model: {', '.join(exposed)}"
            )


def build_dayboard_agent(
    settings: Settings | None = None,
    *,
    tools: list | None = None,
    session: AsyncSession | None = None,
    context: UserContext | None = None,
    run_id: UUID | None = None,
    session_lock: asyncio.Lock | None = None,
    checkpointer=None,
    compaction_hooks: list[CompactionHook] | None = None,
    clarification_candidates: RunClarificationCandidates | None = None,
    run_unit_of_work: PlatformUnitOfWork | None = None,
):
    resolved_settings = settings or get_settings()
    resolved_tools = tools
    if resolved_tools is None and session is not None and context is not None:
        resolved_tools = build_scheduling_tools(
            session=session,
            context=context,
            run_id=run_id,
            session_lock=session_lock,
            clarification_candidates=clarification_candidates,
            run_unit_of_work=run_unit_of_work,
        )
    resolved_tools = list(resolved_tools or [])
    _validate_model_visible_tool_fields(resolved_tools)

    resolved_context = context or UserContext(
        user_id=resolved_settings.default_user_id,
        timezone=resolved_settings.default_timezone,
        locale=resolved_settings.default_locale,
    )
    config = AppConfig(
        model_name=resolved_settings.agent_model_name,
        model_headers=_model_headers(resolved_settings, context, run_id),
        model_options=_model_options(resolved_settings, context),
        system_prompt=build_dayboard_system_prompt(),
        summarization_enabled=resolved_settings.agent_summarization_enabled,
        summarization_model_name=resolved_settings.agent_summarization_model_name,
        summarization_summary_prompt=DAYBOARD_SUMMARY_PROMPT,
        summarization_normal_trigger_tokens=(
            resolved_settings.agent_summarization_normal_trigger_tokens
        ),
        summarization_emergency_trigger_tokens=(
            resolved_settings.agent_summarization_emergency_trigger_tokens
        ),
        summarization_message_ceiling=(resolved_settings.agent_summarization_message_ceiling),
        summarization_target_tokens=resolved_settings.agent_summarization_target_tokens,
        summarization_min_growth_tokens=(resolved_settings.agent_summarization_min_growth_tokens),
        summarization_max_emergency_compactions=(
            resolved_settings.agent_summarization_max_emergency_compactions
        ),
    )
    plugins = build_dayboard_plugins(
        tools=resolved_tools,
        runtime_context=build_runtime_scheduling_context(resolved_context),
        clarification_candidates=clarification_candidates,
    )
    # North's own frozen FunctionPlugin is compatible at runtime, but its
    # AgentPlugin protocol incorrectly declares these metadata fields writable.
    return build_agent(
        config,
        plugins=cast(Sequence[AgentPlugin], plugins),
        checkpointer=checkpointer,
        compaction_hooks=compaction_hooks,
    )
