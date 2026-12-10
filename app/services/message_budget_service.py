from datetime import datetime, timezone
from enum import Enum

from sqlalchemy.orm import Session

from app.core.config import settings
from app.repositories.message_usage_repository import MessageUsageRepository


class BudgetStatus(str, Enum):
    OK = "ok"
    SOFT = "soft"  # auto-reply to non-owners is off
    HARD = "hard"  # nothing is sent at all


class MessageBudgetService:
    """Per-calendar-month (UTC) count of outbound WhatsApp messages, persisted in the DB."""

    def __init__(self, db: Session):
        self.db = db
        self.repo = MessageUsageRepository(db)

    @staticmethod
    def month_key(now: datetime | None = None) -> str:
        return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m")

    def count(self, now: datetime | None = None) -> int:
        return self.repo.get_count(self.month_key(now))

    def status(self, now: datetime | None = None) -> BudgetStatus:
        count = self.count(now)
        if count >= settings.MONTHLY_MESSAGE_LIMIT:
            return BudgetStatus.HARD
        if count >= settings.MONTHLY_SOFT_LIMIT:
            return BudgetStatus.SOFT
        return BudgetStatus.OK

    def record_sent(self, now: datetime | None = None) -> None:
        self.repo.increment(self.month_key(now))
        self.db.commit()

    def claim_soft_warning(self, now: datetime | None = None) -> bool:
        claimed = self.repo.claim_soft_warning(self.month_key(now))
        self.db.commit()
        return claimed

    def usage_text(self, now: datetime | None = None) -> str:
        return (
            f"📊 WhatsApp messages sent in {self.month_key(now)} (UTC): {self.count(now)}\n"
            f"Soft limit: {settings.MONTHLY_SOFT_LIMIT} (auto-reply to others stops)\n"
            f"Hard limit: {settings.MONTHLY_MESSAGE_LIMIT} (nothing is sent)"
        )

    def soft_warning_text(self, now: datetime | None = None) -> str:
        return (
            f"⚠️ Monthly WhatsApp limit is near: {self.count(now)} of "
            f"{settings.MONTHLY_MESSAGE_LIMIT} messages used. Now: auto-reply paused; "
            "new messages are saved but not replied. Your own chats still get replies. "
            "The counter resets next month (UTC)."
        )
