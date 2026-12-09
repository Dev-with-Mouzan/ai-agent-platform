"""Sender roles. The role is decided server-side from the verified sender number."""

import re
from enum import Enum

from app.core.config import settings


class Role(str, Enum):
    OWNER = "owner"
    OTHER = "other"


def normalize_number(value: str) -> str:
    """Keep digits only (drops '+', spaces, dashes)."""
    return re.sub(r"\D", "", value or "")


def resolve_role(sender_id: str) -> Role:
    """OWNER only if OWNER_PHONE is set and matches; otherwise OTHER (fail safe)."""
    owner = normalize_number(settings.OWNER_PHONE)
    if owner and normalize_number(sender_id) == owner:
        return Role.OWNER
    return Role.OTHER


def is_do_not_reply(sender_id: str) -> bool:
    number = normalize_number(sender_id)
    if not number:
        return False
    blocked = {normalize_number(n) for n in settings.DO_NOT_REPLY.split(",")}
    return number in blocked
