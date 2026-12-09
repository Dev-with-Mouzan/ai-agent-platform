import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import rate_limit
from app.core.config import settings


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    rate_limit.reset_rate_limits()
    monkeypatch.setitem(settings.__dict__, "RATE_LIMIT_PER_MIN", 3)
    yield
    rate_limit.reset_rate_limits()
    rate_limit.set_clock(None)


def test_allows_up_to_limit_then_blocks():
    assert [rate_limit.check_rate_limit("a") for _ in range(4)] == [True, True, True, False]


def test_keys_are_independent():
    for _ in range(3):
        rate_limit.check_rate_limit("a")
    assert rate_limit.check_rate_limit("b") is True


def test_window_slides():
    now = [1000.0]
    rate_limit.set_clock(lambda: now[0])
    for _ in range(3):
        assert rate_limit.check_rate_limit("a")
    assert not rate_limit.check_rate_limit("a")
    now[0] += 61
    assert rate_limit.check_rate_limit("a")


def test_chat_endpoint_returns_429_with_retry_after():
    from app.api.dependencies.services import get_agent_service
    from app.api.routers.chat import router

    class Svc:
        async def chat(self, req):
            return {"conversation_id": "1", "response": "ok"}

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_agent_service] = lambda: Svc()
    client = TestClient(app)
    body = {"platform_user_id": "u1", "display_name": "n", "message": "hi"}
    codes = [client.post("/api/v1/chat", json=body).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    r = client.post("/api/v1/chat", json=body)
    assert int(r.headers["Retry-After"]) >= 1
