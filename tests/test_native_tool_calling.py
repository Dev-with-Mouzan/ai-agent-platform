"""
Native tool calling: the LLM decides tools itself.

Message contract after a tool call (Groq/OpenAI require it):
    assistant(tool_calls=[...ids]) -> one tool message per tool_call_id.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.runner import AgentRunner
from app.api.dependencies.database import get_db_session
from app.api.dependencies.llm import get_llm_provider
from app.core.config import settings
from app.database.base import Base
from app.database.models.message import Message
from app.database.session import get_db
import app.database.models  # noqa: F401
from app.llm.providers.groq_provider import GroqProvider
from app.llm.schemas import LLMMessage, LLMResponse, LLMToolCall, MessageRole
from app.main import app
from tests.fixtures.llm import ScriptedLLMProvider


def _state(text: str) -> dict:
    return {
        "conversation_id": str(uuid.uuid4()),
        "user_id": "u1",
        "messages": [LLMMessage(role=MessageRole.USER, content=text)],
        "latest_message": text,
        "tool_iterations": 0,
    }


def _text(content: str) -> LLMResponse:
    return LLMResponse(content=content, model="scripted")


def _tools(*calls: LLMToolCall) -> LLMResponse:
    return LLMResponse(content="", model="scripted", tool_calls=list(calls))


def _call(call_id: str, name: str, **arguments) -> LLMToolCall:
    return LLMToolCall(id=call_id, name=name, arguments=arguments)


# ------------------------------- graph level -------------------------------

@pytest.mark.asyncio
async def test_calculator_call_sends_assistant_tool_calls_then_tool_message():
    provider = ScriptedLLMProvider(
        [
            _tools(_call("call_1", "calculator", expression="25 * 4")),
            _text("25 * 4 = 100"),
        ]
    )

    result = await AgentRunner(provider).run(_state("what is 25*4?"))

    assert result["response"] == "25 * 4 = 100"
    assert len(provider.calls) == 2

    # tool schemas are offered to the model on the first call
    offered = {t["function"]["name"] for t in provider.calls[0].tools}
    assert {"calculator", "datetime"} <= offered

    assistant, tool = provider.calls[1].messages[-2:]
    assert assistant.role == MessageRole.ASSISTANT
    assert [c.id for c in assistant.tool_calls] == ["call_1"]
    assert tool.role == MessageRole.TOOL
    assert tool.tool_call_id == "call_1"
    assert tool.content == "100"

    # final state ends with plain assistant text, no tool_calls
    assert result["messages"][-1].role == MessageRole.ASSISTANT
    assert result["messages"][-1].content == "25 * 4 = 100"
    assert not result["messages"][-1].tool_calls


@pytest.mark.asyncio
async def test_datetime_call_returns_tool_message_with_timezone():
    provider = ScriptedLLMProvider(
        [
            _tools(_call("call_dt", "datetime", timezone="UTC")),
            _text("It is noon UTC."),
        ]
    )

    result = await AgentRunner(provider).run(_state("what time is it?"))

    tool = provider.calls[1].messages[-1]
    assert tool.role == MessageRole.TOOL
    assert tool.tool_call_id == "call_dt"
    assert "UTC" in tool.content
    assert result["response"] == "It is noon UTC."


@pytest.mark.asyncio
async def test_two_tool_calls_in_one_response_get_one_tool_message_each():
    provider = ScriptedLLMProvider(
        [
            _tools(
                _call("call_a", "calculator", expression="2 + 3"),
                _call("call_b", "datetime", timezone="UTC"),
            ),
            _text("5 and the time."),
        ]
    )

    result = await AgentRunner(provider).run(_state("2+3 and the time?"))

    assistant, tool_a, tool_b = provider.calls[1].messages[-3:]
    assert assistant.role == MessageRole.ASSISTANT
    assert [c.id for c in assistant.tool_calls] == ["call_a", "call_b"]
    assert (tool_a.role, tool_a.tool_call_id, tool_a.content) == (
        MessageRole.TOOL, "call_a", "5",
    )
    assert (tool_b.role, tool_b.tool_call_id) == (MessageRole.TOOL, "call_b")
    assert "UTC" in tool_b.content
    assert len(provider.calls) == 2  # executed together, one extra LLM pass
    assert result["response"] == "5 and the time."


@pytest.mark.asyncio
async def test_unknown_tool_becomes_error_tool_message_not_a_crash():
    provider = ScriptedLLMProvider(
        [
            _tools(_call("call_x", "does_not_exist")),
            _text("Sorry, that tool is unavailable."),
        ]
    )

    result = await AgentRunner(provider).run(_state("do the thing"))

    tool = provider.calls[1].messages[-1]
    assert tool.tool_call_id == "call_x"
    assert tool.content.startswith("Error:")
    assert result["response"] == "Sorry, that tool is unavailable."


@pytest.mark.asyncio
async def test_max_tool_iterations_stops_a_looping_model(monkeypatch):
    monkeypatch.setattr(settings, "MAX_TOOL_ITERATIONS", 2)
    provider = ScriptedLLMProvider(
        [_tools(_call(f"call_{i}", "calculator", expression="1+1")) for i in range(10)]
    )

    result = await AgentRunner(provider).run(_state("loop forever"))

    assert len(provider.calls) == 3  # 2 tool rounds + 1 forced final pass
    assert result["response"]
    assert not result["messages"][-1].tool_calls


@pytest.mark.asyncio
async def test_slash_tool_fallback_still_works_without_native_tool_calling():
    provider = ScriptedLLMProvider(
        [_text("ignored"), _text("The result is 100")],
        tool_calling=False,
    )

    result = await AgentRunner(provider).run(_state("/tool calc 25 * 4"))

    assert provider.calls[0].tools is None
    assistant, tool = provider.calls[1].messages[-2:]
    assert assistant.tool_calls[0].name == "calculator"
    assert tool.tool_call_id == assistant.tool_calls[0].id
    assert tool.content == "100"
    assert result["response"] == "The result is 100"


# ------------------------------- persistence -------------------------------

def test_only_final_assistant_text_is_saved_to_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    provider = ScriptedLLMProvider(
        [
            _tools(_call("call_1", "calculator", expression="6 * 7")),
            _text("42"),
        ]
    )
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_db_session] = override_get_db
    app.dependency_overrides[get_llm_provider] = lambda: provider
    try:
        response = TestClient(app).post(
            "/api/v1/chat",
            json={
                "platform": "web",
                "platform_user_id": "db_user",
                "display_name": "DB User",
                "message": "6*7?",
            },
        )
        assert response.status_code == 200
        assert response.json()["response"] == "42"

        with Session() as db:
            contents = sorted(m.content for m in db.query(Message).all())
        assert contents == sorted(["6*7?", "42"])
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# ------------------------------- Groq provider -------------------------------

def test_groq_converts_assistant_tool_calls_and_tool_messages():
    messages = [
        LLMMessage(role=MessageRole.USER, content="hi"),
        LLMMessage(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=[_call("c1", "calculator", expression="1+1")],
        ),
        LLMMessage(role=MessageRole.TOOL, content="2", tool_call_id="c1"),
    ]

    converted = GroqProvider._convert_messages(messages)

    assert isinstance(converted[1], AIMessage)
    assert converted[1].tool_calls[0]["id"] == "c1"
    assert converted[1].tool_calls[0]["name"] == "calculator"
    assert converted[1].tool_calls[0]["args"] == {"expression": "1+1"}
    assert isinstance(converted[2], ToolMessage)
    assert converted[2].tool_call_id == "c1"
    assert converted[2].content == "2"


@pytest.mark.asyncio
async def test_groq_generate_binds_tools_and_returns_every_tool_call():
    class FakeClient:
        bound = None

        def bind_tools(self, tools):
            FakeClient.bound = tools
            return self

        async def ainvoke(self, messages):
            return AIMessage(
                content="",
                tool_calls=[
                    {"id": "a", "name": "calculator", "args": {"expression": "1+1"}},
                    {"id": "b", "name": "datetime", "args": {}},
                ],
            )

    provider = GroqProvider()
    provider._client = FakeClient()
    schemas = [{"type": "function", "function": {"name": "calculator"}}]

    response = await provider.generate(
        [LLMMessage(role=MessageRole.USER, content="x")],
        tools=schemas,
    )

    assert FakeClient.bound == schemas
    assert [(c.id, c.name, c.arguments) for c in response.tool_calls] == [
        ("a", "calculator", {"expression": "1+1"}),
        ("b", "datetime", {}),
    ]
