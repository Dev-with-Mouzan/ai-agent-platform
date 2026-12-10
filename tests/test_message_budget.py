"""Monthly WhatsApp message budget guard (soft limit 950, hard limit 1000 by default)."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from structlog.testing import capture_logs

from app.channels.schemas import ChannelType, IncomingChannelMessage
from app.core.config import settings
from app.core.roles import Role
from app.database import models  # noqa: F401
from app.database.base import Base
from app.database.models.app_state import AppState  # noqa: F401
from app.database.models.message import Message
from app.database.models.message_usage import MessageUsage
from app.database.models.pending_notification import PendingNotification  # noqa: F401
from app.database.models.user import User
from app.repositories.conversation_repository import ConversationRepository
from app.repositories.message_repository import MessageRepository
from app.repositories.user_repository import UserRepository
from app.services.agent_service import AgentService
from app.services.assistant_state_service import AssistantStateService
from app.services.channel_service import RATE_LIMIT_REPLY, ChannelService
from app.services.conversation_service import ConversationService
from app.services.message_budget_service import BudgetStatus, MessageBudgetService
from app.services.message_service import MessageService
from app.services.user_service import UserService

OWNER = "923001234567"
ALI = "923009999999"
DEC = datetime(2026, 12, 15, tzinfo=timezone.utc)
JAN = datetime(2027, 1, 1, 0, 0, 1, tzinfo=timezone.utc)
WARNING_PHRASE = "auto-reply paused; new messages are saved but not replied"


@pytest.fixture(autouse=True)
def limits(monkeypatch):
    monkeypatch.setattr(settings, "MONTHLY_MESSAGE_LIMIT", 1000)
    monkeypatch.setattr(settings, "MONTHLY_SOFT_LIMIT", 950)


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


# ------------------------------ budget service ------------------------------

def test_record_sent_increments_and_persists_across_sessions(session_factory):
    first = MessageBudgetService(session_factory())
    first.record_sent(now=DEC)
    first.record_sent(now=DEC)
    assert MessageBudgetService(session_factory()).count(now=DEC) == 2


def test_new_month_starts_at_zero(session_factory):
    budget = MessageBudgetService(session_factory())
    budget.record_sent(now=DEC)
    budget.record_sent(now=DEC)
    assert budget.count(now=JAN) == 0
    budget.record_sent(now=JAN)
    assert (budget.count(now=DEC), budget.count(now=JAN)) == (2, 1)


@pytest.mark.parametrize(
    "count,expected",
    [(0, BudgetStatus.OK), (949, BudgetStatus.OK), (950, BudgetStatus.SOFT),
     (999, BudgetStatus.SOFT), (1000, BudgetStatus.HARD), (1200, BudgetStatus.HARD)],
)
def test_status_thresholds(session_factory, count, expected):
    db = session_factory()
    db.add(MessageUsage(month="2026-12", count=count))
    db.commit()
    assert MessageBudgetService(db).status(now=DEC) is expected


def test_custom_limits_are_honoured(session_factory, monkeypatch):
    monkeypatch.setattr(settings, "MONTHLY_MESSAGE_LIMIT", 10)
    monkeypatch.setattr(settings, "MONTHLY_SOFT_LIMIT", 5)
    budget = MessageBudgetService(session_factory())
    for _ in range(5):
        budget.record_sent(now=DEC)
    assert budget.status(now=DEC) is BudgetStatus.SOFT
    for _ in range(5):
        budget.record_sent(now=DEC)
    assert budget.status(now=DEC) is BudgetStatus.HARD


def test_soft_warning_is_claimed_once_per_month(session_factory):
    budget = MessageBudgetService(session_factory())
    assert budget.claim_soft_warning(now=DEC) is True
    assert budget.claim_soft_warning(now=DEC) is False
    assert MessageBudgetService(session_factory()).claim_soft_warning(now=DEC) is False
    assert budget.claim_soft_warning(now=JAN) is True


def test_usage_text_shows_count_and_limits(session_factory):
    budget = MessageBudgetService(session_factory())
    budget.record_sent(now=DEC)
    text = budget.usage_text(now=DEC)
    assert "1" in text and "950" in text and "1000" in text and "2026-12" in text


# ------------------------------ channel service ------------------------------

class FakeAgent:
    def __init__(self):
        self.chat = AsyncMock(return_value=SimpleNamespace(response="pong", conversation_id="c"))
        self.save_inbound = MagicMock()


@pytest.fixture
def env(monkeypatch, session_factory):
    monkeypatch.setattr(settings, "OWNER_PHONE", OWNER)
    monkeypatch.setattr(settings, "DO_NOT_REPLY", "")
    monkeypatch.setattr("app.services.channel_service.check_rate_limit", lambda key: True)
    db = session_factory()
    e = SimpleNamespace(db=db, agent=FakeAgent(), n=0)
    e.client = SimpleNamespace(
        send_text_message=AsyncMock(return_value={}),
        mark_message_as_read=AsyncMock(return_value=True),
    )
    e.service = ChannelService(e.agent, e.client, db=db)
    e.state = AssistantStateService(db)
    e.budget = MessageBudgetService(db)

    async def send(sender, text="hi"):
        e.n += 1
        return await e.service.process_incoming_message(IncomingChannelMessage(
            channel=ChannelType.WHATSAPP, sender_id=sender, display_name="Ali",
            message_id=f"wamid.{e.n}", text=text))

    def seed(count):
        db.add(MessageUsage(month=e.budget.month_key(), count=count))
        db.commit()

    def sent_to(number):
        return [c.kwargs["text"] for c in e.client.send_text_message.call_args_list
                if c.kwargs["recipient_id"] == number]

    e.send, e.seed, e.sent_to = send, seed, sent_to
    yield e
    db.close()


async def test_non_owner_reply_and_owner_report_are_each_counted(env):
    env.state.touch_owner_inbound()
    await env.send(ALI)
    assert env.client.send_text_message.await_count == 2
    assert env.budget.count() == 2


async def test_mark_as_read_is_not_counted(env):
    await env.send(OWNER)
    env.client.mark_message_as_read.assert_awaited_once()
    assert env.budget.count() == 1  # only the reply


async def test_rate_limit_reply_is_counted(env, monkeypatch):
    monkeypatch.setattr("app.services.channel_service.check_rate_limit", lambda key: False)
    await env.send(ALI)
    assert env.sent_to(ALI) == [RATE_LIMIT_REPLY]
    assert env.budget.count() == 1


async def test_digest_is_counted(env):
    env.state.queue_notification("missed report")
    await env.send(OWNER)  # reply + one digest
    assert env.budget.count() == 2


async def test_failed_send_is_not_counted(env):
    env.client.send_text_message = AsyncMock(side_effect=RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        await env.send(OWNER)
    assert env.budget.count() == 0


async def test_soft_limit_non_owner_gets_no_agent_reply_or_report(env):
    env.state.touch_owner_inbound()
    env.seed(950)
    assert await env.send(ALI) is None
    env.agent.chat.assert_not_called()
    env.client.send_text_message.assert_not_called()
    env.agent.save_inbound.assert_called_once()


async def test_soft_limit_owner_still_gets_replies(env):
    env.seed(950)
    await env.send(OWNER, "hello")
    env.agent.chat.assert_awaited_once()
    # the reply, then the one-time soft warning (month started already at the soft limit)
    replies = env.sent_to(OWNER)
    assert replies[0] == "pong" and WARNING_PHRASE in replies[1] and len(replies) == 2


async def test_soft_limit_non_owner_message_is_stored_and_nothing_sent(env):
    env.seed(950)
    agent_service = AgentService(
        db=env.db,
        user_service=UserService(UserRepository(env.db)),
        conversation_service=ConversationService(ConversationRepository(env.db)),
        message_service=MessageService(MessageRepository(env.db)),
        agent_runner=SimpleNamespace(run=AsyncMock()),
    )
    env.service = ChannelService(agent_service, env.client, db=env.db)

    await env.send(ALI, "are you there?")

    env.client.send_text_message.assert_not_called()
    env.client.mark_message_as_read.assert_not_called()
    agent_service.agent_runner.run.assert_not_called()
    assert env.db.scalar(select(User).where(User.platform_user_id == ALI)) is not None
    stored = env.db.scalars(select(Message)).all()
    assert [(m.role, m.content) for m in stored] == [("user", "are you there?")]


async def test_crossing_soft_limit_sends_owner_one_warning_per_month(env):
    env.state.touch_owner_inbound()
    env.seed(949)
    await env.send(ALI)  # reply -> 950 -> warning
    warnings = [t for t in env.sent_to(OWNER) if WARNING_PHRASE in t]
    assert len(warnings) == 1
    assert env.sent_to(OWNER) == warnings  # the per-message report was suppressed

    await env.send(ALI)  # now soft: saved only
    await env.send(OWNER, "status?")  # owner still served
    assert len([t for t in env.sent_to(OWNER) if WARNING_PHRASE in t]) == 1


async def test_soft_warning_is_queued_when_owner_window_is_closed(env):
    env.seed(949)
    await env.send(ALI)
    assert env.sent_to(OWNER) == []
    assert any(WARNING_PHRASE in t for t in env.state.pop_pending())


async def test_hard_limit_sends_nothing_and_logs_warning(env):
    env.state.touch_owner_inbound()
    env.seed(1000)
    with capture_logs() as logs:
        assert await env.send(ALI) is None
        assert await env.send(OWNER, "/usage") is None
        assert await env.send(OWNER, "hello") is None
    env.client.send_text_message.assert_not_called()
    env.client.mark_message_as_read.assert_not_called()
    env.agent.chat.assert_not_called()
    assert env.agent.save_inbound.call_count == 3
    assert any(e["log_level"] == "warning" for e in logs)
    assert env.budget.count() == 1000


async def test_hard_limit_does_not_drop_queued_reports(env):
    env.seed(1000)
    env.state.queue_notification("keep me")
    await env.send(OWNER)
    assert env.state.pop_pending() == ["keep me"]


async def test_usage_command_replies_with_count_and_limits(env):
    env.seed(12)
    await env.send(OWNER, "/usage")
    (text,) = env.sent_to(OWNER)
    assert "12" in text and "950" in text and "1000" in text
    env.agent.chat.assert_not_called()
    assert env.budget.count() == 13
