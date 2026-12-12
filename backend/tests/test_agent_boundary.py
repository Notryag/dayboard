from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fake_runtime import fake_executor_factory
from north import ClarificationRequest
from north.runtime import MemoryStreamBridge
from structlog.testing import capture_logs

from app.agent.factory import build_dayboard_agent
from app.agent.run_execution import DayboardRunExecutionDriver
from app.agent.run_result_projection import project_run_result
from app.core.config import Settings
from app.domain.identity import UserContext
from app.domain.runs import AgentRun, AgentRunStatus
from app.services.provider_budget_service import ProviderBudgetService


def test_suggestions_belong_to_the_message_without_pending_state() -> None:
    request = ClarificationRequest(
        question="会议几点开始？",
        response_kind="single_choice",
        options=("09:00", "14:00", "其他时间"),
    )
    outcome = project_run_result(SimpleNamespace(clarification=request), presentation_parts=[])
    assert outcome.presentation.payload["suggestions"] == list(request.options)


def test_build_dayboard_agent_uses_configured_model_name(monkeypatch) -> None:
    captured = {}

    def fake_build_agent(
        config,
        *,
        plugins=(),
        checkpointer=None,
        compaction_hooks=None,
    ):
        del checkpointer, compaction_hooks
        captured["model_name"] = config.model_name
        captured["model_headers"] = config.model_headers
        captured["model_options"] = config.model_options
        captured["system_prompt"] = config.system_prompt
        captured["plugins"] = plugins
        captured["summarization_enabled"] = config.summarization_enabled
        captured["summarization_summary_prompt"] = config.summarization_summary_prompt
        captured["summarization_normal_trigger_tokens"] = config.summarization_normal_trigger_tokens
        captured["summarization_emergency_trigger_tokens"] = (
            config.summarization_emergency_trigger_tokens
        )
        captured["summarization_message_ceiling"] = config.summarization_message_ceiling
        captured["summarization_target_tokens"] = config.summarization_target_tokens
        captured["summarization_min_growth_tokens"] = config.summarization_min_growth_tokens
        captured["summarization_max_emergency_compactions"] = (
            config.summarization_max_emergency_compactions
        )
        return {"agent": "fake"}

    monkeypatch.setattr("app.agent.factory.build_agent", fake_build_agent)

    agent = build_dayboard_agent(Settings(APP_MODEL_NAME="openai:gpt-test"), tools=["tool"])

    assert agent == {"agent": "fake"}
    assert captured["model_name"] == "openai:gpt-test"
    assert captured["model_headers"] == {}
    assert captured["model_options"] == {"max_tokens": 2048, "max_retries": 0}
    assert "scheduling assistant" in captured["system_prompt"]
    assert [plugin.plugin_id for plugin in captured["plugins"]] == [
        "dayboard.tools",
        "dayboard.scheduling",
    ]
    assert captured["summarization_enabled"] is True
    assert captured["summarization_normal_trigger_tokens"] == 6000
    assert captured["summarization_emergency_trigger_tokens"] == 12000
    assert captured["summarization_message_ceiling"] == 60
    assert captured["summarization_target_tokens"] == 2000
    assert captured["summarization_min_growth_tokens"] == 3000
    assert captured["summarization_max_emergency_compactions"] == 2
    assert "{messages}" in captured["summarization_summary_prompt"]
    assert "no more than 250 words" in captured["summarization_summary_prompt"]
    assert len(captured["summarization_summary_prompt"]) < 800


def test_build_dayboard_agent_attaches_trusted_northgate_metadata(
    monkeypatch,
    user_context: UserContext,
) -> None:
    captured = {}
    run_id = UUID("00000000-0000-0000-0000-000000000401")

    def fake_build_agent(
        config,
        *,
        plugins=(),
        checkpointer=None,
        compaction_hooks=None,
    ):
        del plugins, checkpointer, compaction_hooks
        captured["model_headers"] = config.model_headers
        return {"agent": "fake"}

    monkeypatch.setattr("app.agent.factory.build_agent", fake_build_agent)

    build_dayboard_agent(
        Settings(
            APP_MODEL_NAME="openai:gpt-test",
            DAYBOARD_NORTHGATE_METADATA_ENABLED=True,
        ),
        tools=[],
        context=user_context,
        run_id=run_id,
    )

    assert captured["model_headers"] == {
        "Northgate-Metadata": (f'{{"user_id":"{user_context.user_id}","run_id":"{run_id}"}}')
    }


def test_build_dayboard_agent_requires_trusted_context_for_northgate_metadata() -> None:
    with pytest.raises(ValueError, match="trusted user context and run ID"):
        build_dayboard_agent(
            Settings(
                APP_MODEL_NAME="openai:gpt-test",
                DAYBOARD_NORTHGATE_METADATA_ENABLED=True,
            ),
            tools=[],
        )


def test_build_dayboard_agent_selects_northgate_for_canary_user(
    monkeypatch,
    user_context: UserContext,
) -> None:
    captured = {}
    run_id = UUID("00000000-0000-0000-0000-000000000402")

    def fake_build_agent(
        config,
        *,
        plugins=(),
        checkpointer=None,
        compaction_hooks=None,
    ):
        del plugins, checkpointer, compaction_hooks
        captured["model_headers"] = config.model_headers
        captured["model_options"] = config.model_options
        return {"agent": "fake"}

    monkeypatch.setattr("app.agent.factory.build_agent", fake_build_agent)
    settings = Settings(
        APP_MODEL_NAME="openai:gpt-test",
        DAYBOARD_NORTHGATE_BASE_URL="http://northgate:8080/v1/gateways/dayboard/openai",
        DAYBOARD_NORTHGATE_APPLICATION_KEY="northgate-key",
        DAYBOARD_NORTHGATE_CANARY_USER_IDS=str(user_context.user_id),
    )

    build_dayboard_agent(
        settings,
        tools=[],
        context=user_context,
        run_id=run_id,
    )

    assert captured["model_options"]["base_url"] == (
        "http://northgate:8080/v1/gateways/dayboard/openai"
    )
    assert captured["model_options"]["api_key"].get_secret_value() == "northgate-key"
    assert captured["model_options"]["model_kwargs"]["prompt_cache_key"].startswith(
        "dayboard-scheduling-v1-"
    )
    assert "Northgate-Metadata" in captured["model_headers"]


def test_build_dayboard_agent_keeps_non_canary_user_on_default_connection(
    monkeypatch,
    user_context: UserContext,
) -> None:
    captured = {}

    def fake_build_agent(
        config,
        *,
        plugins=(),
        checkpointer=None,
        compaction_hooks=None,
    ):
        del plugins, checkpointer, compaction_hooks
        captured["model_headers"] = config.model_headers
        captured["model_options"] = config.model_options
        return {"agent": "fake"}

    monkeypatch.setattr("app.agent.factory.build_agent", fake_build_agent)
    settings = Settings(
        APP_MODEL_NAME="openai:gpt-test",
        DAYBOARD_NORTHGATE_BASE_URL="http://northgate:8080/v1/gateways/dayboard/openai",
        DAYBOARD_NORTHGATE_APPLICATION_KEY="northgate-key",
        DAYBOARD_NORTHGATE_CANARY_USER_IDS=("00000000-0000-0000-0000-000000000099"),
    )

    build_dayboard_agent(
        settings,
        tools=[],
        context=user_context,
        run_id=UUID("00000000-0000-0000-0000-000000000403"),
    )

    assert captured["model_options"]["model_kwargs"]["prompt_cache_key"].startswith(
        "dayboard-scheduling-v1-"
    )
    assert "base_url" not in captured["model_options"]
    assert "api_key" not in captured["model_options"]
    assert captured["model_headers"] == {}


def test_build_dayboard_agent_uses_stable_partitioned_prompt_cache_key(
    monkeypatch,
    user_context: UserContext,
) -> None:
    captured = []

    def fake_build_agent(
        config,
        *,
        plugins=(),
        checkpointer=None,
        compaction_hooks=None,
    ):
        del plugins, checkpointer, compaction_hooks
        captured.append(config.model_options["model_kwargs"]["prompt_cache_key"])
        return {"agent": "fake"}

    monkeypatch.setattr("app.agent.factory.build_agent", fake_build_agent)
    settings = Settings(APP_MODEL_NAME="openai:gpt-test")

    build_dayboard_agent(settings, tools=[], context=user_context)
    build_dayboard_agent(settings, tools=[], context=user_context)

    assert captured[0] == captured[1]
    assert captured[0].startswith("dayboard-scheduling-v1-")
    assert captured[0].rsplit("-", 1)[1].isdigit()


def test_build_dayboard_agent_does_not_send_openai_cache_key_to_other_providers(
    monkeypatch,
    user_context: UserContext,
) -> None:
    captured = {}

    def fake_build_agent(
        config,
        *,
        plugins=(),
        checkpointer=None,
        compaction_hooks=None,
    ):
        del plugins, checkpointer, compaction_hooks
        captured.update(config.model_options)
        return {"agent": "fake"}

    monkeypatch.setattr("app.agent.factory.build_agent", fake_build_agent)

    build_dayboard_agent(
        Settings(APP_MODEL_NAME="anthropic:claude-test"),
        tools=[],
        context=user_context,
    )

    assert captured == {"max_tokens": 2048, "max_retries": 0}


def test_build_dayboard_agent_does_not_duplicate_clarification_tool(monkeypatch) -> None:
    def fake_build_agent(
        config,
        *,
        plugins=(),
        checkpointer=None,
        compaction_hooks=None,
    ):
        del plugins, checkpointer, compaction_hooks
        del config
        return {"agent": "fake"}

    monkeypatch.setattr("app.agent.factory.build_agent", fake_build_agent)
    from north.tools.builtin import ask_clarification

    build_dayboard_agent(
        Settings(APP_MODEL_NAME="openai:gpt-test"),
        tools=[ask_clarification],
    )


def test_build_dayboard_agent_rejects_trusted_context_in_tool_schema() -> None:
    class UnsafeTool:
        name = "search_knowledge"
        args = {"query": {"type": "string"}, "user_id": {"type": "string"}}

    with pytest.raises(
        ValueError,
        match="search_knowledge.*trusted server context.*user_id",
    ):
        build_dayboard_agent(
            Settings(APP_MODEL_NAME="openai:gpt-test"),
            tools=[UnsafeTool()],
        )


async def test_dayboard_driver_maps_north_clarification_result_to_platform_outcome(
    user_context: UserContext,
    monkeypatch,
) -> None:
    built = {}
    outcomes = []
    run_id = uuid4()
    now = datetime.now(UTC)
    run = AgentRun(
        id=run_id,
        user_id=user_context.user_id,
        thread_id=uuid4(),
        status=AgentRunStatus.running,
        message_count=1,
        first_human_message="安排会议",
        created_at=now,
        updated_at=now,
    )

    def fake_build_dayboard_agent(*args, **kwargs):
        built["run_id"] = kwargs["run_id"]
        built["context"] = kwargs["context"]
        built["compaction_hooks"] = kwargs["compaction_hooks"]
        return {"agent": "fake"}

    def fake_agent_factory(context, run_id, compaction_hooks):
        return fake_build_dayboard_agent(
            context=context,
            run_id=run_id,
            compaction_hooks=list(compaction_hooks),
        )

    async def fake_invoker(**kwargs):
        assert kwargs["agent_factory"]() == {"agent": "fake"}
        assert kwargs["config"]["configurable"]["thread_id"] != str(run_id)
        assert kwargs["config"]["configurable"]["checkpoint_ns"] == "dayboard-time-v2"
        assert kwargs["context"]["run_id"] == str(run_id)
        assert len(built["compaction_hooks"]) == 1
        return {
            "clarification_request": {
                "question": "几点开始？",
                "response_kind": "free_text",
                "options": [],
            },
            "messages": [],
        }

    async def complete(outcome) -> None:
        outcomes.append(outcome)

    async def fail(failure) -> bool:
        del failure
        return True

    settings = Settings(
        APP_MODEL_NAME="openai:gpt-test",
        DAYBOARD_PROVIDER_BUDGET_STORAGE_URL="memory://",
    )
    driver = DayboardRunExecutionDriver(
        coordinator=SimpleNamespace(restore_receipt_parts=AsyncMock(return_value=[])),
        budget_guard=ProviderBudgetService(settings),
        provider_usage=SimpleNamespace(),
        persist_runtime_event=AsyncMock(),
        agent_factory=fake_agent_factory,
        model_name=settings.agent_model_name,
        stream_bridge=MemoryStreamBridge(),
        executor_factory=fake_executor_factory(fake_invoker),
    )

    await driver.execute(
        user_context,
        run,
        "安排会议",
        on_completed=complete,
        on_failed=fail,
    )

    assert built["context"] == user_context
    assert built["run_id"] == run_id
    assert outcomes[0].result_message == "几点开始？"


async def test_dayboard_driver_logs_and_projects_failure(
    user_context: UserContext,
) -> None:
    recorded_failures = []

    async def failing_invoker(**kwargs):
        del kwargs
        raise RuntimeError("provider unavailable")

    async def complete(outcome) -> None:
        del outcome

    async def fail(failure) -> bool:
        recorded_failures.append((failure.error_type, failure.error_message))
        return True

    now = datetime.now(UTC)
    run = AgentRun(
        id=uuid4(),
        user_id=user_context.user_id,
        thread_id=uuid4(),
        status=AgentRunStatus.running,
        message_count=1,
        first_human_message="安排会议",
        created_at=now,
        updated_at=now,
    )
    settings = Settings(
        APP_MODEL_NAME="openai:gpt-test",
        DAYBOARD_PROVIDER_BUDGET_STORAGE_URL="memory://",
    )
    driver = DayboardRunExecutionDriver(
        coordinator=SimpleNamespace(restore_receipt_parts=AsyncMock(return_value=[])),
        budget_guard=ProviderBudgetService(settings),
        provider_usage=SimpleNamespace(),
        persist_runtime_event=AsyncMock(),
        agent_factory=lambda context, run_id, compaction_hooks: object(),
        model_name=settings.agent_model_name,
        stream_bridge=MemoryStreamBridge(),
        executor_factory=fake_executor_factory(failing_invoker),
    )

    with capture_logs() as logs:
        with pytest.raises(RuntimeError, match="provider unavailable"):
            await driver.execute(
                user_context,
                run,
                "安排会议",
                on_completed=complete,
                on_failed=fail,
            )

    assert recorded_failures == [("RuntimeError", "provider unavailable")]
    assert any(event["event"] == "dayboard.command.failed" for event in logs)


async def test_native_clarification_tool(monkeypatch):
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage, HumanMessage

    from app.agent.factory import build_dayboard_agent
    from app.core.config import Settings

    from langgraph.checkpoint.memory import InMemorySaver

    captured = []

    class ToolModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            captured.extend(tools)
            return self

    model = ToolModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "ask_clarification",
                        "id": "ask-1",
                        "args": {
                            "question": "哪项体检？",
                            "response_kind": "single_choice",
                            "options": ["周一体检", "周二体检"],
                        },
                    }
                ],
            ),
            AIMessage(content="请选择体检。"),
        ]
    )
    monkeypatch.setattr("north.agent.create_chat_model", lambda *args, **kwargs: model)
    agent = build_dayboard_agent(
        Settings(APP_MODEL_NAME="openai:test", NORTH_SUMMARIZATION_ENABLED=False),
        tools=[],
        checkpointer=InMemorySaver(),
    )
    config = {"configurable": {"thread_id": str(uuid4())}}
    result = await agent.ainvoke({"messages": [HumanMessage(content="改期体检")]}, config)
    assert result["clarification_request"]["question"] == "哪项体检？"
    assert list(result["clarification_request"]["options"]) == ["周一体检", "周二体检"]
    ask_tools = [tool for tool in captured if getattr(tool, "name", None) == "ask_clarification"]
    assert ask_tools
    assert all("candidate_set_key" not in tool.args for tool in ask_tools)
    reply = await agent.ainvoke({"messages": [HumanMessage(content="周一体检")]}, config)
    assert not reply.get("clarification_request")
    assert [m.content for m in reply["messages"] if isinstance(m, HumanMessage)] == [
        "改期体检",
        "周一体检",
    ]
