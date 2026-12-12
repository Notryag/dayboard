from __future__ import annotations

import json
from datetime import datetime

import httpx

from app.agent.evals import runner as eval_runner
from app.agent.evals.clarifications import ClarificationFlowExpectation
from app.agent.evals.oracles import BEIJING_TIMEZONE, EvalTemplateContext, ExpectedScheduleItem


async def test_same_title_suggestions_match_local_time_even_when_reordered() -> None:
    flow = ClarificationFlowExpectation(
        option_count=2,
        option_titles=("同步", "同步"),
        option_local_starts=("2026-07-30T09:00", "2026-07-31T09:00"),
        resume={},
    )
    options = ["2026-07-31 09:00 同步", "2026-07-30 09:00 同步"]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "role": "assistant",
                        "run_id": "source",
                        "presentation": {"payload": {"suggestions": options}},
                    }
                ]
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://test"
    ) as client:
        result = await eval_runner.inspect_clarification(
            client, thread_id="thread", source_run_id="source", expectation=flow, variables={}
        )
        assert result["selected_text"] == options[1]
        options[0] = options[1]
        ambiguous = await eval_runner.inspect_clarification(
            client, thread_id="thread", source_run_id="source", expectation=flow, variables={}
        )
        assert not ambiguous["passed"]


async def test_clarification_flow_submits_selected_text_as_a_new_command() -> None:
    templates = EvalTemplateContext.capture(
        now=datetime(2026, 7, 29, 12, 0, tzinfo=BEIJING_TIMEZONE)
    )
    flow = ClarificationFlowExpectation(
        option_count=1,
        option_titles=("同步{tag}",),
        option_local_starts=("{tomorrow}T09:00",),
        select_index=0,
        resume={
            "expected_tools": {"cancel_calendar_entry": 1},
            "expected_schedule": (
                ExpectedScheduleItem(
                    kind="calendar",
                    title="同步{tag}",
                    status="cancelled",
                    timing_kind="timed",
                    local_start="{tomorrow}T09:00",
                    local_end="{tomorrow}T10:00",
                ),
            ),
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/threads/thread-1/messages":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "role": "assistant",
                            "run_id": "source-run-1",
                            "presentation": {
                                "payload": {"suggestions": ["2026-07-30 09:00 同步abc123"]}
                            },
                        }
                    ]
                },
            )
        if request.url.path == "/api/threads/thread-1/command-runs":
            assert json.loads(request.content) == {"message": "2026-07-30 09:00 同步abc123"}
            assert request.method == "POST"
            assert request.headers["Idempotency-Key"] == ("eval:execution-1:case-1:clarification:1")
            return httpx.Response(202, json={"run_id": "resume-run-1"})
        if request.url.path == "/api/runs/resume-run-1":
            return httpx.Response(200, json={"id": "resume-run-1", "status": "completed"})
        if request.url.path == "/api/runs/resume-run-1/events":
            return httpx.Response(
                200,
                json=[
                    {
                        "event_type": "tool_call_completed",
                        "extension": {
                            "kind": "north.tool-call",
                            "schema_version": 1,
                            "payload": {"tool_name": "cancel_calendar_entry"},
                        },
                    }
                ],
            )
        if request.url.path == "/api/calendar-entries":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "entry-1",
                            "title": "同步abc123",
                            "status": "cancelled",
                            "timing_kind": "timed",
                            "scheduled_date": None,
                            "start_time": "2026-07-30T01:00:00+00:00",
                            "end_time": "2026-07-30T02:00:00+00:00",
                            "timezone": "Asia/Shanghai",
                            "created_by_run_id": "setup-run-1",
                        }
                    ],
                    "next_cursor": None,
                },
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://test"
    ) as client:
        result = await eval_runner._run_clarification_flow(
            client,
            thread_id="thread-1",
            source_run_id="source-run-1",
            flow=flow,
            variables=templates.variables(tag="abc123"),
            execution_id="execution-1",
            case_id="case-1",
            turn_index=1,
            timeout=1,
        )

    assert result["passed"] is True
    assert result["resume"]["run_id"] == "resume-run-1"
    assert result["resume"]["schedule_match"] is True
