"""
End-to-end API tests.

* Fast tests: SQLite in-memory + DummyLLMProvider, no .env / network needed.
* Integration tests (@pytest.mark.integration): real Postgres + Groq, skipped
  unless a real DATABASE_URL and GROQ_API_KEY are configured.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies.database import get_db_session
from app.api.dependencies.llm import get_llm_provider
from app.core.config import settings
from app.database.base import Base
from app.database.session import get_db
import app.database.models  # noqa: F401  (register models on Base.metadata)
from app.main import app
from tests.fixtures.llm import DummyLLMProvider

# Values injected by tests/conftest.py when no real config exists.
_DUMMY_KEY = "test-key"
_DUMMY_DB_MARKER = "user:pass@localhost:5432/test"

_has_real_config = (
    settings.GROQ_API_KEY != _DUMMY_KEY
    and _DUMMY_DB_MARKER not in settings.DATABASE_URL
)

requires_real_services = pytest.mark.skipif(
    not _has_real_config,
    reason="needs real DATABASE_URL and GROQ_API_KEY",
)


@pytest.fixture
def client():
    """TestClient backed by SQLite in-memory and a dummy LLM."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False
    )

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_db_session] = override_get_db
    app.dependency_overrides[get_llm_provider] = lambda: DummyLLMProvider()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.fixture
def real_client():
    return TestClient(app)


def _chat_payload(message: str) -> dict:
    return {
        "platform": "web",
        "platform_user_id": "test_user_001",
        "display_name": "Test User",
        "message": message,
    }


# --------------------------- fast (SQLite + dummy LLM) ---------------------------

def test_root_endpoint(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "message" in response.json()


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_e2e_chat_workflow(client: TestClient) -> None:
    response = client.post("/api/v1/chat", json=_chat_payload("Hello! What is your name?"))
    assert response.status_code == 200
    data = response.json()
    assert "conversation_id" in data
    assert data["response"] == "Dummy response"


def test_e2e_tool_execution_workflow(client: TestClient) -> None:
    response = client.post("/api/v1/chat", json=_chat_payload("/tool Calculate 25 * 4"))
    assert response.status_code == 200
    data = response.json()
    assert "conversation_id" in data
    assert len(data["response"]) > 0


# --------------------------- integration (real Postgres + Groq) ---------------------------

@pytest.mark.integration
@requires_real_services
def test_integration_health_endpoint(real_client: TestClient) -> None:
    response = real_client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


@pytest.mark.integration
@requires_real_services
def test_integration_chat_workflow(real_client: TestClient) -> None:
    response = real_client.post("/api/v1/chat", json=_chat_payload("Hello! What is your name?"))
    assert response.status_code == 200
    data = response.json()
    assert "conversation_id" in data
    assert len(data["response"]) > 0


@pytest.mark.integration
@requires_real_services
def test_integration_tool_execution_workflow(real_client: TestClient) -> None:
    response = real_client.post("/api/v1/chat", json=_chat_payload("/tool calc 25 * 4"))
    assert response.status_code == 200
    assert "response" in response.json()
