"""Webhook hardening: 403 on bad signature, background processing with its own
DB session, dedupe by wa message id, status updates ignored, rate limiting."""
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies.llm import get_llm_provider
from app.database.base import Base
import app.database.models  # noqa: F401
from app.database.models.processed_message import ProcessedMessage
from app.database.models.message import Message
from app.main import app
from tests.fixtures.llm import DummyLLMProvider

URL = "/api/v1/channels/whatsapp/webhook"


def _payload(msg_id="wamid.1", sender="15551234567", text="Hello"):
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "contacts": [{"profile": {"name": "T"}, "wa_id": sender}],
            "messages": [{"from": sender, "id": msg_id, "timestamp": "1700000000",
                          "type": "text", "text": {"body": text}}],
        }}]}],
    }


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    monkeypatch.setattr("app.services.channel_service.SessionLocal", Session)
    monkeypatch.setattr("app.channels.whatsapp.router.verify_whatsapp_signature",
                        lambda body, sig: True)
    monkeypatch.setattr("app.services.channel_service.check_rate_limit", lambda key: True)
    send = AsyncMock(return_value={})
    monkeypatch.setattr("app.channels.whatsapp.client.WhatsAppClient.send_text_message", send)
    monkeypatch.setattr("app.channels.whatsapp.client.WhatsAppClient.mark_message_as_read",
                        AsyncMock(return_value=True))
    app.dependency_overrides[get_llm_provider] = lambda: DummyLLMProvider()
    try:
        yield type("Env", (), {"client": TestClient(app), "Session": Session, "send": send})
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_invalid_signature_returns_403(env, monkeypatch):
    monkeypatch.setattr("app.channels.whatsapp.router.verify_whatsapp_signature",
                        lambda body, sig: False)
    r = env.client.post(URL, json=_payload())
    assert r.status_code == 403
    env.send.assert_not_called()


def test_message_processed_in_background_with_own_session(env):
    r = env.client.post(URL, json=_payload())
    assert r.status_code == 200
    env.send.assert_awaited_once()
    assert env.send.await_args.kwargs["text"] == "Dummy response"
    with env.Session() as db:
        assert db.scalar(select(func.count()).select_from(ProcessedMessage)) == 1
        assert db.scalar(select(func.count()).select_from(Message)) == 2


def test_duplicate_message_id_is_skipped_silently(env):
    assert env.client.post(URL, json=_payload()).status_code == 200
    assert env.client.post(URL, json=_payload()).status_code == 200
    assert env.send.await_count == 1
    with env.Session() as db:
        assert db.scalar(select(func.count()).select_from(Message)) == 2


def test_status_updates_are_ignored(env):
    payload = {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [
        {"field": "messages", "value": {"messaging_product": "whatsapp",
         "statuses": [{"id": "wamid.1", "status": "delivered", "recipient_id": "1"}]}}]}]}
    r = env.client.post(URL, json=payload)
    assert r.status_code == 200
    env.send.assert_not_called()
    with env.Session() as db:
        assert db.scalar(select(func.count()).select_from(ProcessedMessage)) == 0


def test_rate_limited_sender_gets_friendly_reply_and_no_agent_run(env, monkeypatch):
    keys = []
    monkeypatch.setattr("app.services.channel_service.check_rate_limit",
                        lambda key: keys.append(key) or False)
    r = env.client.post(URL, json=_payload(sender="15559999999"))
    assert r.status_code == 200
    assert keys == ["wa:15559999999"]
    env.send.assert_awaited_once()
    assert "too fast" in env.send.await_args.kwargs["text"]
    with env.Session() as db:
        assert db.scalar(select(func.count()).select_from(Message)) == 0


def test_processing_failure_does_not_break_response(env, monkeypatch):
    monkeypatch.setattr("app.services.agent_service.AgentService.chat",
                        AsyncMock(side_effect=RuntimeError("boom")))
    assert env.client.post(URL, json=_payload()).status_code == 200
