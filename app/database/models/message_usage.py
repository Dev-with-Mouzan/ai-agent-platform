from sqlalchemy import Boolean, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import BaseModel


class MessageUsage(BaseModel):
    """Outbound WhatsApp messages sent in one calendar month (UTC), e.g. month='2026-12'."""

    __tablename__ = "message_usage"

    month: Mapped[str] = mapped_column(String(7), unique=True, nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    soft_warning_sent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
