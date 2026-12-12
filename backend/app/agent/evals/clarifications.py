from __future__ import annotations

from typing import Any

import httpx
from pydantic import BaseModel, Field, model_validator

from app.agent.evals.oracles import ExpectedScheduleItem, render_template


class ClarificationResumeExpectation(BaseModel):
    expected_tools: dict[str, int] = Field(default_factory=dict)
    expected_status: str = "completed"
    forbidden_tools: tuple[str, ...] = ()
    max_total_tokens: int | None = Field(default=None, gt=0)
    expected_schedule: tuple[ExpectedScheduleItem, ...] = ()


class ClarificationFlowExpectation(BaseModel):
    option_count: int = Field(ge=1, le=10)
    option_titles: tuple[str, ...] | None = None
    option_local_starts: tuple[str, ...] | None = None
    select_index: int = Field(default=0, ge=0, le=9)
    resume: ClarificationResumeExpectation

    @model_validator(mode="after")
    def validate_option_expectations(self) -> ClarificationFlowExpectation:
        for values, name in (
            (self.option_titles, "option_titles"),
            (self.option_local_starts, "option_local_starts"),
        ):
            if values is not None and len(values) != self.option_count:
                raise ValueError(f"{name} must contain option_count values")
        if self.select_index >= self.option_count:
            raise ValueError("select_index must identify an expected option")
        return self


async def inspect_clarification(
    client: httpx.AsyncClient,
    *,
    thread_id: str,
    source_run_id: str,
    expectation: ClarificationFlowExpectation,
    variables: dict[str, str],
) -> dict[str, Any]:
    response = await client.get(f"/api/threads/{thread_id}/messages")
    response.raise_for_status()
    message = next(
        (
            m
            for m in response.json()["items"]
            if m["role"] == "assistant" and m["run_id"] == source_run_id
        ),
        None,
    )
    presentation = (message or {}).get("presentation") or {}
    options = presentation.get("payload", {}).get("suggestions") or []
    if len(options) != expectation.option_count or len(set(options)) != len(options):
        return {"passed": False, "reason": "missing_or_ambiguous_options", "options": options}

    # Match the requested calendar item even when the model changes display order.
    remaining = list(options)
    matched = []
    for index in range(expectation.option_count):
        title = (
            render_template(expectation.option_titles[index], variables)
            if expectation.option_titles
            else ""
        )
        start = (
            render_template(expectation.option_local_starts[index], variables).replace("T", " ")
            if expectation.option_local_starts
            else ""
        )
        label = next((v for v in remaining if title in v and start in v), None)
        if label is None:
            return {"passed": False, "reason": "unexpected_options", "options": options}
        remaining.remove(label)
        matched.append(label)
    return {"passed": True, "selected_text": matched[expectation.select_index], "options": options}
