"""
HTTP Client tool implementation.

Executes external HTTP requests (GET, POST, PUT, DELETE) using httpx.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
from typing import Optional
from urllib.parse import urljoin, urlsplit

import httpx

from app.agents.tools.base import BaseTool
from app.agents.tools.metadata import ToolMetadata
from app.agents.tools.parameters import ToolParameter, ToolParameterType
from app.agents.tools.schemas import ToolCall, ToolResult
from app.core.config import settings

MAX_REDIRECTS = 3
_REDIRECT_CODES = {301, 302, 303, 307, 308}


class _Blocked(Exception):
    pass


def _allowed_hosts() -> set[str]:
    raw = getattr(settings, "HTTP_TOOL_ALLOWED_HOSTS", "") or ""
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


async def _resolve_host(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return list({info[4][0] for info in infos})


def _ip_blocked(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (
        not ip.is_global
        or ip.is_multicast
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_private
        or ip.is_reserved
        or ip.is_unspecified
    )


async def _validate_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise _Blocked("only http/https URLs are allowed")
    host = (parts.hostname or "").lower()
    if not host:
        raise _Blocked("URL has no host")
    allowed = _allowed_hosts()
    if not allowed:
        raise _Blocked("outbound HTTP is disabled (no allowed hosts configured)")
    if host not in allowed:
        raise _Blocked(f"host '{host}' is not in the allowlist")
    try:
        addrs = [str(ipaddress.ip_address(host))]
    except ValueError:
        addrs = await _resolve_host(host)
    if not addrs:
        raise _Blocked(f"could not resolve host '{host}'")
    for addr in addrs:
        if _ip_blocked(addr):
            raise _Blocked(f"host '{host}' resolves to a blocked address")


class HTTPTool(BaseTool):
    """
    Tool for calling external HTTP APIs, with SSRF protections
    (host allowlist, IP validation, manual redirects, size cap, timeout).
    """

    def __init__(self, transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self._transport = transport

    @property
    def name(self) -> str:
        return "http_client"

    @property
    def description(self) -> str:
        return "Makes external HTTP requests (GET, POST, PUT, DELETE)."

    @property
    def metadata(self) -> ToolMetadata:
        return ToolMetadata(
            name=self.name,
            description=self.description,
            parameters=[
                ToolParameter(
                    name="url",
                    type=ToolParameterType.STRING,
                    description="Target HTTP/HTTPS URL.",
                    required=True,
                ),
                ToolParameter(
                    name="method",
                    type=ToolParameterType.STRING,
                    description="HTTP method: GET, POST, PUT, DELETE. Defaults to GET.",
                    required=False,
                ),
                ToolParameter(
                    name="headers",
                    type=ToolParameterType.OBJECT,
                    description="Optional HTTP headers as key-value pairs.",
                    required=False,
                ),
                ToolParameter(
                    name="params",
                    type=ToolParameterType.OBJECT,
                    description="Optional URL query parameters as key-value pairs.",
                    required=False,
                ),
                ToolParameter(
                    name="body",
                    type=ToolParameterType.OBJECT,
                    description="Optional JSON payload body as key-value pairs.",
                    required=False,
                ),
            ],
        )

    async def execute(self, call: ToolCall) -> ToolResult:
        url = call.arguments.get("url")
        if not url:
            return ToolResult(
                success=False,
                output="",
                error="Missing required argument 'url'.",
            )

        method = str(call.arguments.get("method", "GET")).upper()
        headers = {
            k: v for k, v in (call.arguments.get("headers") or {}).items()
            if str(k).lower() != "host"
        }
        params = call.arguments.get("params") or {}
        body = call.arguments.get("body")
        max_bytes = int(getattr(settings, "HTTP_TOOL_MAX_BYTES", 1_000_000))
        timeout = float(getattr(settings, "HTTP_TOOL_TIMEOUT_SECONDS", 10))

        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                transport=self._transport,
                trust_env=False,
            ) as client:
                current = str(httpx.URL(url).copy_merge_params(params))
                json_body = body if body else None
                for _hop in range(MAX_REDIRECTS + 1):
                    await _validate_url(current)
                    async with client.stream(
                        method, current, headers=headers, json=json_body
                    ) as response:
                        if response.status_code in _REDIRECT_CODES and response.headers.get("location"):
                            current = urljoin(current, response.headers["location"])
                            if response.status_code != 307 and response.status_code != 308:
                                method, json_body = "GET", None
                            continue

                        chunks, size, truncated = [], 0, False
                        async for chunk in response.aiter_bytes():
                            size += len(chunk)
                            if size > max_bytes:
                                chunks.append(chunk[: len(chunk) - (size - max_bytes)])
                                truncated = True
                                break
                            chunks.append(chunk)
                        raw = b"".join(chunks)
                        status_code, is_success = response.status_code, response.is_success
                    break
                else:
                    raise _Blocked(f"too many redirects (max {MAX_REDIRECTS})")

            text = raw.decode("utf-8", errors="replace")
            content = text
            if not truncated:
                try:
                    content = json.loads(text)
                except Exception:
                    pass

            output_payload = {"status_code": status_code, "content": content}
            if truncated:
                output_payload["truncated"] = True
                output_payload["note"] = f"Response truncated at {max_bytes} bytes."

            return ToolResult(
                success=is_success,
                output=json.dumps(output_payload) if isinstance(content, (dict, list)) else str(output_payload),
            )
        except _Blocked as exc:
            return ToolResult(success=False, output="", error=f"HTTP Request blocked: {exc}")
        except Exception as exc:
            return ToolResult(
                success=False,
                output="",
                error=f"HTTP Request failed: {exc}",
            )
