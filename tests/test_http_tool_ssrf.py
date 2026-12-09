import json

import httpx
import pytest

from app.agents.tools.implementations import http_tool
from app.agents.tools.implementations.http_tool import HTTPTool
from app.agents.tools.schemas import ToolCall
from app.core.config import settings


@pytest.fixture
def cfg(monkeypatch):
    def _set(**kw):
        for k, v in kw.items():
            monkeypatch.setitem(settings.__dict__, k, v)
    _set(HTTP_TOOL_ALLOWED_HOSTS="api.example.com,other.example.com",
         HTTP_TOOL_MAX_BYTES=1000, HTTP_TOOL_TIMEOUT_SECONDS=5)
    return _set


@pytest.fixture
def dns(monkeypatch):
    table = {}

    async def fake(host):
        return table.get(host, ["93.184.216.34"])

    monkeypatch.setattr(http_tool, "_resolve_host", fake)
    return table


def _tool(handler):
    return HTTPTool(transport=httpx.MockTransport(handler))


async def _run(tool, url, **args):
    return await tool.execute(ToolCall(tool_name="http_client", arguments={"url": url, **args}))


def ok_handler(request):
    return httpx.Response(200, json={"hello": "world"})


async def test_allowed_host_succeeds(cfg, dns):
    r = await _run(_tool(ok_handler), "https://api.example.com/x")
    assert r.success and "hello" in r.output


async def test_empty_allowlist_denies_all(cfg, dns):
    cfg(HTTP_TOOL_ALLOWED_HOSTS="")
    r = await _run(_tool(ok_handler), "https://api.example.com/x")
    assert not r.success and "allow" in r.error.lower()


async def test_unlisted_host_denied(cfg, dns):
    r = await _run(_tool(ok_handler), "https://evil.com/x")
    assert not r.success


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://api.example.com/x", "gopher://api.example.com"])
async def test_non_http_scheme_denied(cfg, dns, url):
    r = await _run(_tool(ok_handler), url)
    assert not r.success


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254",
    "0.0.0.0", "224.0.0.1", "::1", "fc00::1", "fe80::1", "ff02::1", "::ffff:127.0.0.1",
])
async def test_blocked_ips(cfg, dns, ip):
    dns["api.example.com"] = [ip]
    r = await _run(_tool(ok_handler), "https://api.example.com/x")
    assert not r.success and "blocked" in r.error.lower()


async def test_any_blocked_ip_among_many_blocks(cfg, dns):
    dns["api.example.com"] = ["93.184.216.34", "10.0.0.1"]
    r = await _run(_tool(ok_handler), "https://api.example.com/x")
    assert not r.success


async def test_ip_literal_private_blocked_even_if_allowlisted(cfg, dns):
    cfg(HTTP_TOOL_ALLOWED_HOSTS="169.254.169.254")
    r = await _run(_tool(ok_handler), "http://169.254.169.254/latest/meta-data")
    assert not r.success


async def test_redirect_to_unlisted_host_blocked(cfg, dns):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://evil.com/"})

    r = await _run(_tool(handler), "https://api.example.com/x")
    assert not r.success and seen == ["https://api.example.com/x"]


async def test_redirect_to_private_ip_blocked(cfg, dns):
    dns["other.example.com"] = ["169.254.169.254"]

    def handler(request):
        return httpx.Response(302, headers={"Location": "https://other.example.com/"})

    r = await _run(_tool(handler), "https://api.example.com/x")
    assert not r.success and "blocked" in r.error.lower()


async def test_redirect_to_allowed_host_followed(cfg, dns):
    def handler(request):
        if request.url.host == "api.example.com":
            return httpx.Response(302, headers={"Location": "https://other.example.com/y"})
        return httpx.Response(200, json={"ok": 1})

    r = await _run(_tool(handler), "https://api.example.com/x")
    assert r.success


async def test_too_many_redirects(cfg, dns):
    def handler(request):
        return httpx.Response(302, headers={"Location": "https://api.example.com/again"})

    r = await _run(_tool(handler), "https://api.example.com/x")
    assert not r.success and "redirect" in r.error.lower()


async def test_response_size_capped(cfg, dns):
    def handler(request):
        return httpx.Response(200, content=b"a" * 50_000)

    r = await _run(_tool(handler), "https://api.example.com/x")
    assert r.success
    payload = r.output
    assert len(payload) < 2000 and "truncated" in payload.lower()


async def test_missing_url_still_errors(cfg, dns):
    r = await HTTPTool().execute(ToolCall(tool_name="http_client", arguments={}))
    assert not r.success
