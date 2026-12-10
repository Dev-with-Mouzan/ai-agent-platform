from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models.message_usage import MessageUsage


class MessageUsageRepository:
    """Data access for monthly message counters. Never commits (the service owns the transaction)."""

    def __init__(self, db: Session):
        self.db = db

    def get_count(self, month: str) -> int:
        return self.db.scalar(select(MessageUsage.count).where(MessageUsage.month == month)) or 0

    def _ensure_row(self, month: str) -> None:
        if self.db.scalar(select(MessageUsage.id).where(MessageUsage.month == month)) is not None:
            return
        try:
            with self.db.begin_nested():
                self.db.add(MessageUsage(month=month, count=0, soft_warning_sent=False))
        except IntegrityError:
            pass  # another worker created it first

    def increment(self, month: str) -> None:
        """Atomic `count = count + 1` so concurrent workers never lose an update."""
        self._ensure_row(month)
        self.db.execute(
            update(MessageUsage)
            .where(MessageUsage.month == month)
            .values(count=MessageUsage.count + 1)
        )
        self.db.flush()

    def claim_soft_warning(self, month: str) -> bool:
        """Flip soft_warning_sent false -> true; True only for the single caller that did it."""
        self._ensure_row(month)
        result = self.db.execute(
            update(MessageUsage)
            .where(MessageUsage.month == month, MessageUsage.soft_warning_sent.is_(False))
            .values(soft_warning_sent=True)
        )
        self.db.flush()
        return result.rowcount == 1
