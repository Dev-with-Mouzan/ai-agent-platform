"""Reply from the number the user wrote to; log failed deliveries."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from structlog.testing import capture_logs

from app.channels.schemas import ChannelType, IncomingChannelMessage
from app.channels.whatsapp.adapter import WhatsAppAdapter
from app.channels.whatsapp.client import WhatsAppClient
from app.core.config import settings
from app.core.roles import Role
from app.database import models  # noqa: F401
from app.database.base import Base
from app.database.models.app_state import AppState  # noqa: F401
from app.database.models.pending_notification import PendingNotification  # noqa: F401
from app.services.assistant_state_service import AssistantStateService
from app.services.channel_service import RATE_LIMIT_REPLY, ChannelService

OWNER = "923001234567"
ALI = "923009999999"
NEW_ID = "111"
OLD_ID = "222"


def _payload(phone_number_id=OLD_ID, statuses=None, with_message=True):
    value = {"messaging_product": "whatsapp"}
    if phone_number_id is not None:
        value["metadata"] = {"display_phone_number": "1", "phone_number_id": phone_number_id}
    if with_message:
        value["contacts"] = [{"profile": {"name": "Ali"}, "wa_id": ALI}]
        value["messages"] = [{"id": "wamid.1", "from": ALI, "type": "text",
                              "timestamp": "1", "text": {"body": "hi"}}]
    if statuses is not None:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "1", "changes": [{"field": "messages", "value": value}]}]}


# ------------------------------ settings ------------------------------

def test_allowed_ids_default_only(monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", NEW_ID)
    monkeypatch.setattr(settings, "WHATSAPP_ALLOWED_PHONE_NUMBER_IDS", "")
    assert settings.allowed_phone_number_ids() == {NEW_ID}


def test_allowed_ids_extra_ignores_blanks_and_whitespace(monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", NEW_ID)
    monkeypatch.setattr(settings, "WHATSAPP_ALLOWED_PHONE_NUMBER_IDS", f" {OLD_ID} , ,333,")
    assert settings.allowed_phone_number_ids() == {NEW_ID, OLD_ID, "333"}


# ------------------------------ adapter ------------------------------

def test_adapter_captures_phone_number_id():
    msgs = WhatsAppAdapter().normalize_incoming(_payload(OLD_ID))
    assert msgs[0].metadata["phone_number_id"] == OLD_ID


def test_adapter_missing_phone_number_id_is_none():
    msgs = WhatsAppAdapter().normalize_incoming(_payload(None))
    assert msgs[0].metadata.get("phone_number_id") is None


FAILED = {"id": "wamid.out", "status": "failed", "recipient_id": ALI,
          "errors": [{"code": 131047, "title": "Re-engagement message"}]}


def test_failed_status_logs_error_with_details():
    with capture_logs() as logs:
        WhatsAppAdapter().normalize_incoming(_payload(statuses=[FAILED], with_message=False))
    errors = [entry for entry in logs if entry["log_level"] == "error"]
    assert len(errors) == 1
    e = errors[0]
    assert (e["recipient"], e["message_id"]) == (ALI, "wamid.out")
    assert (e["error_code"], e["error_title"]) == (131047, "Re-engagement message")


def test_failed_status_without_errors_field_still_logs():
    status = {"id": "wamid.out", "status": "failed", "recipient_id": ALI}
    with capture_logs() as logs:
        WhatsAppAdapter().normalize_incoming(_payload(statuses=[status], with_message=False))
    errors = [entry for entry in logs if entry["log_level"] == "error"]
    assert len(errors) == 1 and errors[0]["error_code"] is None


@pytest.mark.parametrize("status", ["sent", "delivered", "read"])
def test_non_failed_statuses_are_silent(status):
    st = {"id": "wamid.out", "status": status, "recipient_id": ALI}
    with capture_logs() as logs:
        WhatsAppAdapter().normalize_incoming(_payload(statuses=[st], with_message=False))
    assert [entry for entry in logs if entry["log_level"] in ("error", "warning")] == []


# ------------------------------ client ------------------------------

async def test_client_override_uses_given_number_in_url(monkeypatch):
    urls = []

    def handler(request):
        urls.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        "app.channels.whatsapp.client.httpx.AsyncClient",
        lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)}),
    )
    c = WhatsAppClient(access_token="t", phone_number_id="1")
    await c.send_text_message("123", "hi", phone_number_id="999")
    await c.mark_message_as_read("wamid.1", phone_number_id="999")
    await c.send_text_message("123", "hi")
    assert [u.split("/")[-2] for u in urls] == ["999", "999", "1"]


# ------------------------------ service ------------------------------

@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_PHONE", OWNER)
    monkeypatch.setattr(settings, "DO_NOT_REPLY", "")
    monkeypatch.setattr(settings, "WHATSAPP_PHONE_NUMBER_ID", NEW_ID)
    monkeypatch.setattr(settings, "WHATSAPP_ALLOWED_PHONE_NUMBER_IDS", "")
    monkeypatch.setattr("app.services.channel_service.check_rate_limit", lambda key: True)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    agent = SimpleNamespace(
        chat=AsyncMock(return_value=SimpleNamespace(response="pong", conversation_id="c"))
    )
    client = SimpleNamespace(
        send_text_message=AsyncMock(return_value={}),
        mark_message_as_read=AsyncMock(return_value=True),
    )
    e = SimpleNamespace(db=db, agent=agent, client=client,
                        service=ChannelService(agent, client, db=db),
                        state=AssistantStateService(db))
    e.state.touch_owner_inbound()  # owner window open so reports go out directly

    async def send(phone_number_id, message_id="wamid.1"):
        meta = {} if phone_number_id is None else {"phone_number_id": phone_number_id}
        return await e.service.process_incoming_message(IncomingChannelMessage(
            channel=ChannelType.WHATSAPP, sender_id=ALI, display_name="Ali",
            message_id=message_id, text="hi", metadata=meta))

    e.send = send
    yield e
    db.close()
    engine.dispose()


async def test_message_from_unlisted_number_is_skipped(env):
    result = await env.send(OLD_ID)
    assert result is None
    env.agent.chat.assert_not_called()
    env.client.send_text_message.assert_not_called()  # no reply and no owner report
    env.client.mark_message_as_read.assert_not_called()
    # not claimed: the same message id is processed once its number is allowed
    assert await env.send(NEW_ID) is not None


async def test_skip_logs_warning(env):
    with capture_logs() as logs:
        await env.send(OLD_ID)
    assert any(e["log_level"] == "warning" and e.get("phone_number_id") == OLD_ID for e in logs)


async def test_reply_and_mark_read_use_incoming_number(env, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_ALLOWED_PHONE_NUMBER_IDS", OLD_ID)
    await env.send(OLD_ID)
    reply = env.client.send_text_message.call_args_list[0]
    assert reply.kwargs["recipient_id"] == ALI
    assert reply.kwargs["phone_number_id"] == OLD_ID
    read = env.client.mark_message_as_read.call_args
    assert read.kwargs["phone_number_id"] == OLD_ID


async def test_owner_report_uses_default_number(env, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_ALLOWED_PHONE_NUMBER_IDS", OLD_ID)
    await env.send(OLD_ID)
    report = [c for c in env.client.send_text_message.call_args_list
              if c.kwargs["recipient_id"] == OWNER]
    assert len(report) == 1
    assert report[0].kwargs.get("phone_number_id") is None


async def test_missing_phone_number_id_is_processed_with_default_number(env):
    assert await env.send(None) is not None
    reply = env.client.send_text_message.call_args_list[0]
    assert reply.kwargs.get("phone_number_id") is None


async def test_rate_limit_reply_uses_incoming_number(env, monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_ALLOWED_PHONE_NUMBER_IDS", OLD_ID)
    monkeypatch.setattr("app.services.channel_service.check_rate_limit", lambda key: False)
    await env.send(OLD_ID)
    call = env.client.send_text_message.call_args
    assert call.kwargs["text"] == RATE_LIMIT_REPLY
    assert call.kwargs["phone_number_id"] == OLD_ID
