from datetime import datetime, timezone

from sqlalchemy import DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import BaseModel


class PendingNotification(BaseModel):
    """Owner report waiting for the WhatsApp 24h window to reopen."""

    __tablename__ = "pending_notifications"

    text: Mapped[str] = mapped_column(Text, nullable=False)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
