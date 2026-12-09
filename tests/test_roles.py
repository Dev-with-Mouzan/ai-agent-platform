import pytest

from app.core import roles
from app.core.config import settings
from app.core.roles import Role, normalize_number, resolve_role, is_do_not_reply


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_PHONE", "923001234567")
    monkeypatch.setattr(settings, "DO_NOT_REPLY", "923111111111, +92 322 2222222")


def test_normalize_number_keeps_digits_only():
    assert normalize_number("+92 300-1234567") == "923001234567"


def test_owner_number_resolves_to_owner():
    assert resolve_role("923001234567") is Role.OWNER


def test_owner_number_with_formatting_still_owner():
    assert resolve_role("+92 300 1234567") is Role.OWNER


def test_other_number_is_other():
    assert resolve_role("923009999999") is Role.OTHER


def test_empty_owner_phone_makes_everyone_other(monkeypatch):
    monkeypatch.setattr(settings, "OWNER_PHONE", "")
    assert resolve_role("") is Role.OTHER
    assert resolve_role("923001234567") is Role.OTHER


def test_do_not_reply_list_is_normalized():
    assert is_do_not_reply("923111111111")
    assert is_do_not_reply("923222222222")
    assert not is_do_not_reply("923001234567")


def test_empty_do_not_reply_matches_nobody(monkeypatch):
    monkeypatch.setattr(settings, "DO_NOT_REPLY", "")
    assert not is_do_not_reply("")
