from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import BaseModel


class ProcessedMessage(BaseModel):
    """Records WhatsApp message ids already handled, for webhook dedupe."""

    __tablename__ = "processed_messages"

    wa_message_id: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
    )
