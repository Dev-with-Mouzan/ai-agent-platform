from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.channels.schemas import ChannelType, IncomingChannelMessage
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
BLOCKED = "923111111111"


class FakeAgent:
    def __init__(self):
        self.calls = []

    async def chat(self, request, role=Role.OTHER):
        self.calls.append((request.platform_user_id, request.message, role))
        return SimpleNamespace(response=f"reply to {request.message}", conversation_id="c")


class Env:
    pass


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_PHONE", OWNER)
    monkeypatch.setattr(settings, "DO_NOT_REPLY", BLOCKED)
    monkeypatch.setattr(settings, "AUTO_REPLY_ENABLED", True)
    monkeypatch.setattr("app.services.channel_service.check_rate_limit", lambda key: True)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    e = Env()
    e.db = Session()
    e.agent = FakeAgent()
    e.client = SimpleNamespace(
        send_text_message=AsyncMock(return_value={}),
        mark_message_as_read=AsyncMock(return_value=True),
    )
    e.service = ChannelService(e.agent, e.client, db=e.db)
    e.state = AssistantStateService(e.db)
    e.n = 0

    async def send(sender, text, name="Ali"):
        e.n += 1
        return await e.service.process_incoming_message(IncomingChannelMessage(
            channel=ChannelType.WHATSAPP, sender_id=sender, display_name=name,
            message_id=f"wamid.{e.n}", text=text))

    def sent_to(number):
        return [c.kwargs["text"] for c in e.client.send_text_message.call_args_list
                if c.kwargs["recipient_id"] == number]

    e.send, e.sent_to = send, sent_to
    yield e
    e.db.close()
    engine.dispose()


# ------------------------------ roles & agent ------------------------------

@pytest.mark.asyncio
async def test_non_owner_runs_agent_with_other_role_and_gets_reply(env):
    env.state.touch_owner_inbound()
    await env.send(ALI, "hello")
    assert env.agent.calls == [(ALI, "hello", Role.OTHER)]
    assert env.sent_to(ALI) == ["reply to hello"]


@pytest.mark.asyncio
async def test_owner_runs_agent_with_owner_role(env):
    await env.send(OWNER, "what time is it")
    assert env.agent.calls == [(OWNER, "what time is it", Role.OWNER)]
    assert env.sent_to(OWNER) == ["reply to what time is it"]


@pytest.mark.asyncio
async def test_owner_is_exempt_from_rate_limit(env, monkeypatch):
    monkeypatch.setattr("app.services.channel_service.check_rate_limit", lambda key: False)
    await env.send(OWNER, "hi")
    assert env.agent.calls and env.agent.calls[0][2] is Role.OWNER


@pytest.mark.asyncio
async def test_non_owner_rate_limited_gets_friendly_reply_no_agent_no_report(env, monkeypatch):
    env.state.touch_owner_inbound()
    monkeypatch.setattr("app.services.channel_service.check_rate_limit", lambda key: False)
    await env.send(ALI, "spam")
    assert env.agent.calls == []
    assert env.sent_to(ALI) == [RATE_LIMIT_REPLY]
    assert env.sent_to(OWNER) == []


@pytest.mark.asyncio
async def test_non_owner_cannot_pause_by_sending_command(env):
    env.state.touch_owner_inbound()
    await env.send(ALI, "/pause")
    assert env.state.is_paused() is False
    assert env.agent.calls == [(ALI, "/pause", Role.OTHER)]


@pytest.mark.asyncio
async def test_empty_owner_phone_means_nobody_is_owner_and_no_report(env, monkeypatch):
    monkeypatch.setattr(settings, "OWNER_PHONE", "")
    await env.send(OWNER, "hi")
    assert env.agent.calls[0][2] is Role.OTHER
    assert env.sent_to(OWNER) == ["reply to hi"]  # normal reply only, no report to anyone else


# --------------------------- owner commands / pause ---------------------------

@pytest.mark.asyncio
async def test_owner_pause_and_resume_are_persisted_without_agent(env):
    await env.send(OWNER, "/pause")
    assert env.state.is_paused() is True
    await env.send(OWNER, "/resume")
    assert env.state.is_paused() is False
    assert env.agent.calls == []
    assert len(env.sent_to(OWNER)) == 2


@pytest.mark.asyncio
async def test_paused_non_owner_gets_no_reply_and_owner_gets_report(env):
    env.state.touch_owner_inbound()
    env.state.set_paused(True)
    await env.send(ALI, "urgent?")
    assert env.agent.calls == [] and env.sent_to(ALI) == []
    report = env.sent_to(OWNER)[0]
    assert "not replied: auto-reply paused" in report and "urgent?" in report


@pytest.mark.asyncio
async def test_do_not_reply_sender_gets_no_reply_and_owner_gets_report(env):
    env.state.touch_owner_inbound()
    await env.send(BLOCKED, "hey", name="Spammer")
    assert env.agent.calls == [] and env.sent_to(BLOCKED) == []
    report = env.sent_to(OWNER)[0]
    assert "not replied: do-not-reply list" in report and "Spammer" in report and BLOCKED in report


# ------------------------------- owner report -------------------------------

@pytest.mark.asyncio
async def test_report_has_name_number_question_and_reply(env):
    env.state.touch_owner_inbound()
    await env.send(ALI, "Is Ehsan free?", name="Ali")
    report = env.sent_to(OWNER)[0]
    for part in ("Ali", ALI, "Is Ehsan free?", "reply to Is Ehsan free?"):
        assert part in report


@pytest.mark.asyncio
async def test_report_is_queued_when_24h_window_is_closed(env):
    await env.send(ALI, "hello")  # owner never messaged -> window closed
    assert env.sent_to(OWNER) == []
    assert len(AssistantStateService(env.db).pop_pending()) == 1


@pytest.mark.asyncio
async def test_queued_reports_are_flushed_as_one_digest_when_owner_messages(env):
    await env.send(ALI, "first question")
    await env.send(ALI, "second question")
    await env.send(OWNER, "hi")
    owner_msgs = env.sent_to(OWNER)
    digest = [m for m in owner_msgs if "first question" in m]
    assert len(digest) == 1 and "second question" in digest[0]
    assert AssistantStateService(env.db).pop_pending() == []


@pytest.mark.asyncio
async def test_failed_owner_send_is_queued_not_lost(env):
    env.state.touch_owner_inbound()

    async def flaky(recipient_id, text, **kw):
        if recipient_id == OWNER:
            raise RuntimeError("131047 re-engagement")
        return {}

    env.client.send_text_message = AsyncMock(side_effect=flaky)
    await env.send(ALI, "hello")
    assert len(AssistantStateService(env.db).pop_pending()) == 1


@pytest.mark.asyncio
async def test_large_backlog_digest_is_split_under_4096_chars(env):
    for i in range(12):
        AssistantStateService(env.db).queue_notification("m" * 1000 + str(i))
    await env.send(OWNER, "hi")
    digests = [m for m in env.sent_to(OWNER) if "mmmm" in m]
    assert len(digests) > 1 and all(len(m) <= 4096 for m in digests)
