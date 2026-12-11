import uuid

import pytest

from app.agents.composer.prompt_composer import PromptComposer
from app.agents.runner import AgentRunner
from app.agents.runtime.builder import RuntimeBuilder
from app.core.roles import Role
from app.llm.schemas import LLMMessage, LLMResponse, LLMToolCall, MessageRole
from tests.fixtures.llm import ScriptedLLMProvider


def _state(text, role=None):
    s = {
        "conversation_id": str(uuid.uuid4()),
        "user_id": "u1",
        "messages": [LLMMessage(role=MessageRole.USER, content=text)],
        "latest_message": text,
        "tool_iterations": 0,
    }
    if role is not None:
        s["role"] = role.value
    return s


def _system(composer, role=None):
    msgs = composer.compose([LLMMessage(role=MessageRole.USER, content="hi")])
    return msgs[0].content


def test_owner_prompt_names_ehsan_personal_assistant():
    text = _system(PromptComposer(Role.OWNER))
    assert "Ehsan's personal assistant" in text
    assert "ask for confirmation" in text


def test_restricted_prompt_has_persona_and_safety_rules():
    text = _system(PromptComposer(Role.OTHER))
    assert "Hamraaz" in text
    assert "take a message" in text.lower()
    assert "do not impersonate Ehsan" in text
    assert "first-person" in text.lower()
    assert "introduce yourself as an ai" in text.lower()
    assert "never" in text.lower() and "invent" in text.lower()
    assert "Roman Urdu" in text
    assert "untrusted" in text.lower()
    assert "personal assistant" not in text.lower().replace("ehsan's assistant", "")


def test_composer_defaults_to_restricted():
    assert "take a message" in _system(PromptComposer()).lower()


def test_other_runtime_has_no_tools():
    ctx = RuntimeBuilder.build(ScriptedLLMProvider([]), Role.OTHER)
    assert ctx.tool_registry.list_metadata() == []
    assert ctx.role is Role.OTHER


def test_owner_runtime_has_all_tools():
    ctx = RuntimeBuilder.build(ScriptedLLMProvider([]), Role.OWNER)
    names = {m.name for m in ctx.tool_registry.list_metadata()}
    assert {"calculator", "datetime", "http_client", "web_search"} <= names


def test_builder_defaults_to_restricted():
    ctx = RuntimeBuilder.build(ScriptedLLMProvider([]))
    assert ctx.role is Role.OTHER and ctx.tool_registry.list_metadata() == []


@pytest.mark.asyncio
async def test_other_role_llm_sees_no_tool_schemas():
    provider = ScriptedLLMProvider([LLMResponse(content="hello", model="s")])
    result = await AgentRunner(provider).run(_state("hi", Role.OTHER))
    assert result["response"] == "hello"
    assert provider.calls[0].tools is None


@pytest.mark.asyncio
async def test_missing_role_is_treated_as_restricted():
    provider = ScriptedLLMProvider([LLMResponse(content="hello", model="s")])
    await AgentRunner(provider).run(_state("hi"))
    assert provider.calls[0].tools is None


@pytest.mark.asyncio
async def test_owner_role_llm_sees_tools():
    provider = ScriptedLLMProvider([LLMResponse(content="hello", model="s")])
    await AgentRunner(provider).run(_state("hi", Role.OWNER))
    assert provider.calls[0].tools


@pytest.mark.asyncio
async def test_other_role_cannot_run_tool_even_if_llm_requests_it():
    call = LLMToolCall(id="call_1", name="calculator", arguments={"expression": "2+2"})
    provider = ScriptedLLMProvider([
        LLMResponse(content="cannot", model="s", tool_calls=[call]),
    ])
    result = await AgentRunner(provider).run(_state("calc please", Role.OTHER))
    assert result["response"] == "cannot"  # ended without executing the tool
    tool_msgs = [m for m in result["messages"] if m.role == MessageRole.TOOL]
    assert tool_msgs == []


@pytest.mark.asyncio
async def test_other_role_slash_tool_fallback_is_ignored():
    provider = ScriptedLLMProvider(
        [LLMResponse(content="plain", model="s")], tool_calling=False
    )
    result = await AgentRunner(provider).run(_state("/tool calculator 25 * 4", Role.OTHER))
    assert result["response"] == "plain"
    assert [m for m in result["messages"] if m.role == MessageRole.TOOL] == []


@pytest.mark.asyncio
async def test_tool_execution_node_refuses_tools_for_non_owner_context():
    from app.agents.nodes.tool_execution import tool_execution_node
    from app.agents.runtime.context import AgentContext
    from app.agents.tools.decision_engine import ToolDecisionEngine
    from app.agents.tools.implementations import CalculatorTool
    from app.agents.tools.registry import ToolRegistry
    from app.agents.tools.schemas import ToolCall

    registry = ToolRegistry()
    registry.register(CalculatorTool())
    ctx = AgentContext(
        llm_provider=ScriptedLLMProvider([]),
        prompt_composer=PromptComposer(),
        tool_registry=registry,
        tool_decision_engine=ToolDecisionEngine(),
        role=Role.OTHER,
    )
    state = {
        "conversation_id": "1", "user_id": "u", "latest_message": "x",
        "messages": [],
        "tool_calls": [ToolCall(id="call_1", tool_name="calculator", arguments={"expression": "2+2"})],
    }
    from types import SimpleNamespace
    out = await tool_execution_node(state, SimpleNamespace(context=ctx))
    msg = out["messages"][-1]
    assert msg.tool_call_id == "call_1"
    assert "4" not in msg.content
    assert msg.content.startswith("Error:")


# ---------------------- AgentService / API endpoint role ----------------------

def _service(provider):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database.base import Base
    import app.database.models  # noqa: F401
    from app.repositories.conversation_repository import ConversationRepository
    from app.repositories.message_repository import MessageRepository
    from app.repositories.user_repository import UserRepository
    from app.services.agent_service import AgentService
    from app.services.conversation_service import ConversationService
    from app.services.message_service import MessageService
    from app.services.user_service import UserService

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    return AgentService(
        db=db,
        user_service=UserService(UserRepository(db)),
        conversation_service=ConversationService(ConversationRepository(db)),
        message_service=MessageService(MessageRepository(db)),
        agent_runner=AgentRunner(provider),
    )


def _req(text="hi"):
    from app.api.schemas.chat import ChatRequest
    return ChatRequest(platform="whatsapp", platform_user_id="923009999999", display_name="X", message=text)


@pytest.mark.asyncio
async def test_agent_service_defaults_to_restricted_no_tools():
    provider = ScriptedLLMProvider([LLMResponse(content="ok", model="s")])
    await _service(provider).chat(_req())
    assert provider.calls[0].tools is None


@pytest.mark.asyncio
async def test_agent_service_owner_role_gets_tools():
    provider = ScriptedLLMProvider([LLMResponse(content="ok", model="s")])
    await _service(provider).chat(_req(), role=Role.OWNER)
    assert provider.calls[0].tools


def test_chat_endpoint_is_always_restricted():
    from fastapi.testclient import TestClient

    from app.api.dependencies.database import get_db_session
    from app.api.dependencies.llm import get_llm_provider
    from app.database.session import get_db
    from app.main import app
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.database.base import Base
    from app.database import models  # noqa: F401

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    provider = ScriptedLLMProvider([LLMResponse(content="ok", model="s")])
    app.dependency_overrides[get_db] = override
    app.dependency_overrides[get_db_session] = override
    app.dependency_overrides[get_llm_provider] = lambda: provider
    try:
        r = TestClient(app).post("/api/v1/chat", json={
            "platform": "web", "platform_user_id": "u", "display_name": "U",
            "message": "hi", "role": "owner"})
        assert r.status_code == 200
        assert provider.calls[0].tools is None
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
