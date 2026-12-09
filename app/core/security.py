import hashlib
import hmac
from typing import Optional

import structlog

from app.core.config import settings

logger = structlog.get_logger(__name__)

_PREFIX = "sha256="


def _secret() -> str:
    return getattr(settings, "WHATSAPP_APP_SECRET", "") or ""


def verify_whatsapp_signature(body: bytes, signature_header: Optional[str]) -> bool:
    """
    Verify the X-Hub-Signature-256 header (HMAC-SHA256 of the raw body).

    DEBUG=true with no secret configured is allowed (dev convenience);
    otherwise a missing secret, missing header or bad signature is rejected.
    """
    secret = _secret()
    if not secret:
        if getattr(settings, "DEBUG", False):
            logger.warning("WhatsApp app secret not configured; skipping verification (DEBUG)")
            return True
        logger.error("WhatsApp app secret is not configured; rejecting webhook")
        return False

    if not signature_header or not signature_header.startswith(_PREFIX):
        logger.warning("Missing or malformed X-Hub-Signature-256 header")
        return False

    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    is_valid = hmac.compare_digest(expected, signature_header[len(_PREFIX):])
    if not is_valid:
        logger.warning("WhatsApp webhook signature verification failed")
    return is_valid


def validate_security_config() -> None:
    """Fail fast at startup when production lacks the WhatsApp app secret."""
    if not getattr(settings, "DEBUG", False) and not _secret():
        raise RuntimeError(
            "WHATSAPP_APP_SECRET must be set when DEBUG is false"
        )
