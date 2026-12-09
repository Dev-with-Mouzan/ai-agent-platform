"""WhatsAppClient retry behaviour: retry 5xx/timeouts/network errors, never 4xx."""
import httpx
import pytest

from app.channels.whatsapp.client import WhatsAppClient, WhatsAppClientError


def _client(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real(*args, **kwargs)

    monkeypatch.setattr("app.channels.whatsapp.client.httpx.AsyncClient", factory)
    c = WhatsAppClient(access_token="t", phone_number_id="1")
    c.retry_wait = 0
    return c


async def test_retries_5xx_then_succeeds(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json={"error": "down"})
        return httpx.Response(200, json={"ok": True})

    c = _client(monkeypatch, handler)
    assert await c.send_text_message("123", "hi") == {"ok": True}
    assert len(calls) == 3


async def test_gives_up_after_three_attempts_on_5xx(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(500, json={})

    c = _client(monkeypatch, handler)
    with pytest.raises(WhatsAppClientError):
        await c.send_text_message("123", "hi")
    assert len(calls) == 3


async def test_does_not_retry_4xx(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, json={"error": "bad"})

    c = _client(monkeypatch, handler)
    with pytest.raises(WhatsAppClientError) as ei:
        await c.send_text_message("123", "hi")
    assert ei.value.status_code == 400
    assert len(calls) == 1


async def test_retries_timeouts(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ReadTimeout("slow")

    c = _client(monkeypatch, handler)
    with pytest.raises(WhatsAppClientError):
        await c.send_text_message("123", "hi")
    assert len(calls) == 3
