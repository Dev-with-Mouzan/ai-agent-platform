from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.config import settings
from app.repositories.assistant_state_repository import AssistantStateRepository

PAUSED_KEY = "auto_reply_paused"
OWNER_LAST_INBOUND_KEY = "owner_last_inbound"
WHATSAPP_WINDOW = timedelta(hours=24)


class AssistantStateService:
    """Persisted assistant state: pause flag, owner 24h window, queued owner reports."""

    def __init__(self, db: Session):
        self.db = db
        self.repo = AssistantStateRepository(db)

    def is_paused(self) -> bool:
        value = self.repo.get_value(PAUSED_KEY)
        if value is None:
            return not settings.AUTO_REPLY_ENABLED
        return value == "1"

    def set_paused(self, paused: bool) -> None:
        self.repo.set_value(PAUSED_KEY, "1" if paused else "0")
        self.db.commit()

    def touch_owner_inbound(self, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        self.repo.set_value(OWNER_LAST_INBOUND_KEY, now.isoformat())
        self.db.commit()

    def owner_window_open(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        raw = self.repo.get_value(OWNER_LAST_INBOUND_KEY)
        if raw is None:
            return False
        return now - datetime.fromisoformat(raw) < WHATSAPP_WINDOW

    def queue_notification(self, text: str) -> None:
        self.repo.add_pending(text)
        self.db.commit()

    def pop_pending(self) -> list[str]:
        texts = self.repo.pop_all_pending()
        self.db.commit()
        return texts
