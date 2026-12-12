from __future__ import annotations

import json

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import messages_to_dict
from north import normalize_token_usage

from app.services.provider_budget_service import RunModelBudget, estimate_prompt_tokens


class ModelBudgetCallback(BaseCallbackHandler):
    """Report lead and summary model calls to the same Run budget."""

    raise_error = True
    run_inline = True

    def __init__(self, budget: RunModelBudget) -> None:
        self.budget = budget

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs) -> None:
        params = kwargs.get("invocation_params") or {}
        # Include tool schemas and the complete messages actually sent to the model.
        payload = {
            "messages": [messages_to_dict(batch) for batch in messages],
            "tools": params.get("tools", []),
            "response_format": params.get("response_format"),
        }
        estimate = estimate_prompt_tokens(json.dumps(payload, ensure_ascii=False, default=str))
        self.budget.reserve(run_id, estimate)

    def on_llm_end(self, response, *, run_id, **kwargs) -> None:
        usages = [
            normalize_token_usage(
                getattr(generation.message, "usage_metadata", None),
                getattr(generation.message, "response_metadata", None),
            )
            for batch in response.generations
            for generation in batch
            if hasattr(generation, "message")
        ]
        response_usage = normalize_token_usage(response.llm_output)
        actual = sum(usage.total_tokens for usage in usages if usage is not None)
        if not any(usage is not None for usage in usages) and response_usage is not None:
            actual = response_usage.total_tokens
        self.budget.settle(run_id, actual)
