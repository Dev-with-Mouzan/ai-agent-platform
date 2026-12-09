from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.database.base import Base
from app.database import models  # noqa: F401
from app.database.models.app_state import AppState  # noqa: F401
from app.database.models.pending_notification import PendingNotification  # noqa: F401
from app.services.assistant_state_service import AssistantStateService

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def Session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def test_paused_defaults_from_auto_reply_enabled(Session, monkeypatch):
    with Session() as db:
        monkeypatch.setattr(settings, "AUTO_REPLY_ENABLED", True)
        assert AssistantStateService(db).is_paused() is False
        monkeypatch.setattr(settings, "AUTO_REPLY_ENABLED", False)
        assert AssistantStateService(db).is_paused() is True


def test_pause_survives_a_new_session(Session):
    with Session() as db:
        AssistantStateService(db).set_paused(True)
    with Session() as db:  # simulates a restart
        assert AssistantStateService(db).is_paused() is True
        AssistantStateService(db).set_paused(False)
    with Session() as db:
        assert AssistantStateService(db).is_paused() is False


def test_explicit_resume_overrides_disabled_setting(Session, monkeypatch):
    monkeypatch.setattr(settings, "AUTO_REPLY_ENABLED", False)
    with Session() as db:
        AssistantStateService(db).set_paused(False)
        assert AssistantStateService(db).is_paused() is False


def test_window_closed_until_owner_has_messaged(Session):
    with Session() as db:
        assert AssistantStateService(db).owner_window_open(NOW) is False


def test_window_open_within_24h_and_closed_after(Session):
    with Session() as db:
        svc = AssistantStateService(db)
        svc.touch_owner_inbound(NOW)
        assert svc.owner_window_open(NOW + timedelta(hours=23, minutes=59)) is True
        assert svc.owner_window_open(NOW + timedelta(hours=24, minutes=1)) is False


def test_pending_notifications_pop_in_order_and_clear(Session):
    with Session() as db:
        svc = AssistantStateService(db)
        svc.queue_notification("first")
        svc.queue_notification("second")
    with Session() as db:
        svc = AssistantStateService(db)
        assert svc.pop_pending() == ["first", "second"]
        assert svc.pop_pending() == []
