from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import BaseModel


class AppState(BaseModel):
    """Small persisted key/value store (e.g. auto-reply paused flag)."""

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
