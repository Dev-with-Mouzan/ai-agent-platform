import hashlib
import hmac

import pytest

from app.core import security
from app.core.config import settings

BODY = b'{"a":1}'


def _sig(secret: str, body: bytes = BODY) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _cfg(monkeypatch, debug: bool, secret: str) -> None:
    monkeypatch.setattr(settings, "DEBUG", debug, raising=False)
    monkeypatch.setattr(settings, "WHATSAPP_APP_SECRET", secret, raising=False)


def test_valid_signature(monkeypatch):
    _cfg(monkeypatch, False, "s3cret")
    assert security.verify_whatsapp_signature(BODY, _sig("s3cret")) is True


def test_invalid_signature(monkeypatch):
    _cfg(monkeypatch, False, "s3cret")
    assert security.verify_whatsapp_signature(BODY, _sig("other")) is False


def test_missing_header_with_secret(monkeypatch):
    _cfg(monkeypatch, False, "s3cret")
    assert security.verify_whatsapp_signature(BODY, None) is False


def test_missing_prefix(monkeypatch):
    _cfg(monkeypatch, False, "s3cret")
    assert security.verify_whatsapp_signature(BODY, _sig("s3cret")[7:]) is False


def test_prod_without_secret_rejects(monkeypatch):
    _cfg(monkeypatch, False, "")
    assert security.verify_whatsapp_signature(BODY, _sig("")) is False
    assert security.verify_whatsapp_signature(BODY, None) is False


def test_debug_without_secret_allows(monkeypatch):
    _cfg(monkeypatch, True, "")
    assert security.verify_whatsapp_signature(BODY, None) is True


def test_debug_with_secret_still_verifies(monkeypatch):
    _cfg(monkeypatch, True, "s3cret")
    assert security.verify_whatsapp_signature(BODY, None) is False
    assert security.verify_whatsapp_signature(BODY, _sig("s3cret")) is True


def test_validate_config_raises_in_prod_without_secret(monkeypatch):
    _cfg(monkeypatch, False, "")
    with pytest.raises(RuntimeError):
        security.validate_security_config()


def test_validate_config_ok(monkeypatch):
    _cfg(monkeypatch, False, "x")
    security.validate_security_config()
    _cfg(monkeypatch, True, "")
    security.validate_security_config()
