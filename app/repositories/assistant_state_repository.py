from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database.models.app_state import AppState
from app.database.models.pending_notification import PendingNotification


class AssistantStateRepository:
    """Data access for assistant state. Never commits (the service owns the transaction)."""

    def __init__(self, db: Session):
        self.db = db

    def get_value(self, key: str) -> str | None:
        return self.db.scalar(select(AppState.value).where(AppState.key == key))

    def set_value(self, key: str, value: str) -> None:
        row = self.db.scalar(select(AppState).where(AppState.key == key))
        if row is None:
            self.db.add(AppState(key=key, value=value))
        else:
            row.value = value
        self.db.flush()

    def add_pending(self, text: str) -> None:
        self.db.add(PendingNotification(text=text))
        self.db.flush()

    def pop_all_pending(self) -> list[str]:
        rows = self.db.scalars(
            select(PendingNotification).order_by(PendingNotification.queued_at)
        ).all()
        texts = [r.text for r in rows]
        if rows:
            self.db.execute(
                delete(PendingNotification).where(
                    PendingNotification.id.in_([r.id for r in rows])
                )
            )
        return texts
