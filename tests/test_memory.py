"""
Conversation memory has ONE source: DB history (windowed by AgentService).
The LangGraph graph is stateless between requests (no checkpointer).
"""

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.graph.builder import GraphBuilder
from app.api.dependencies.database import get_db_session
from app.api.dependencies.llm import get_llm_provider
from app.core.config import settings
from app.database.base import Base
from app.database.session import get_db
import app.database.models  # noqa: F401
from app.llm.schemas import LLMResponse
from app.main import app
from tests.fixtures.llm import ScriptedLLMProvider


def _payload(message: str) -> dict:
    return {
        "platform": "web",
        "platform_user_id": "memory_user",
        "display_name": "Memory User",
        "message": message,
    }


def test_graph_is_compiled_without_a_checkpointer():
    assert GraphBuilder.build().checkpointer is None


def test_checkpointer_setting_is_gone():
    assert not hasattr(settings, "CHECKPOINTER_TYPE")


def test_second_turn_sees_first_turn_from_db_history():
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
            LLMResponse(content="Nice to meet you, Sam.", model="scripted"),
            LLMResponse(content="Your name is Sam.", model="scripted"),
        ]
    )
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_db_session] = override_get_db
    app.dependency_overrides[get_llm_provider] = lambda: provider
    try:
        client = TestClient(app)
        assert client.post("/api/v1/chat", json=_payload("My name is Sam")).status_code == 200
        assert client.post("/api/v1/chat", json=_payload("What is my name?")).status_code == 200

        second_call = [m.content for m in provider.calls[1].messages]
        assert "My name is Sam" in second_call
        assert "Nice to meet you, Sam." in second_call
        assert "What is my name?" in second_call
        # each message appears exactly once: no duplicate history source
        assert len(second_call) == len(set(second_call))
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
