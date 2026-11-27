"""Localhost only, without a login (LDR-0010, LDR-0043).

- **Bind**: the server listens on 127.0.0.1 and refuses any other host.
- **Host header**: only ``127.0.0.1``, ``localhost`` or ``[::1]`` (with the port) are served, so a
  web page can't reach the server through a DNS name rebound to 127.0.0.1.
- **Cross-site requests**: a request with an ``Origin`` other than the server's own is refused,
  and no CORS headers are ever sent. State-changing methods also need proof they come from this
  origin: the ``X-AILN-Client`` header (scripts, the CLI; a custom header can't be sent cross-site
  without a CORS preflight, which is never answered) or, for the console's forms, a CSRF token
  matching its cookie (M3).
- **Bodies**: capped by ``Content-Length`` and while streaming; uploads have their own, larger cap.
"""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

from .errors import body

LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]", "::1")
CLIENT_HEADER = b"x-ailn-client"
CSRF_COOKIE = "ailn_csrf"
CSRF_HEADER = b"x-csrf-token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
JSON_LIMIT = 1 << 20  # 1 MiB, as LightRAG's server
UPLOAD_LIMIT = 200 << 20  # one upload request (files are streamed to disk)
UPLOAD_PATH_SUFFIXES = ("/documents/upload", "/ingest/stage")  # the API's upload, the console's staging


def check_bind(host: str) -> None:
    if host not in LOCAL_HOSTS:
        raise ValueError(f"AILN GraphRAG serves 127.0.0.1 only (LDR-0010); refusing to bind {host!r}")


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


class LocalOnly:
    """ASGI middleware enforcing the rules above. ``extra_hosts`` lets tests use TestClient's host."""

    def __init__(self, app: Any, *, port: int, extra_hosts: tuple[str, ...] = ()) -> None:
        self.app = app
        self.port = port
        hosts = {h for h in LOCAL_HOSTS} | set(extra_hosts)
        self.allowed_hosts = hosts | {f"{h}:{port}" for h in hosts}
        self.allowed_origins = {f"http://{h}:{port}" for h in LOCAL_HOSTS} | {f"http://{h}" for h in extra_hosts}

    async def __call__(self, scope: dict, receive: Callable[[], Awaitable[dict]], send: Callable) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        host = headers.get(b"host", b"").decode("latin-1")
        if host not in self.allowed_hosts:
            await _refuse(send, 421, "host_not_allowed", "this server answers 127.0.0.1 and localhost only")
            return
        origin = headers.get(b"origin", b"").decode("latin-1")
        if origin and origin not in self.allowed_origins:
            await _refuse(send, 403, "cross_origin", "requests from other sites are refused")
            return
        method = scope["method"]
        if method not in SAFE_METHODS and not _proves_same_origin(headers):
            await _refuse(
                send,
                403,
                "csrf_required",
                "send the X-AILN-Client header (scripts) or the console's CSRF token",
            )
            return
        path = scope.get("path", "")
        limit = UPLOAD_LIMIT if path.endswith(UPLOAD_PATH_SUFFIXES) else JSON_LIMIT
        length = headers.get(b"content-length")
        if length is not None and length.isdigit() and int(length) > limit:
            await _refuse(send, 413, "too_large", f"request bodies are limited to {limit // (1 << 20)} MiB here")
            return
        started = False

        async def tracking_send(message: dict) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, _capped(receive, limit), tracking_send)
        except _TooLarge:
            if not started:
                await _refuse(send, 413, "too_large", f"request bodies are limited to {limit // (1 << 20)} MiB here")


def _proves_same_origin(headers: dict[bytes, bytes]) -> bool:
    if headers.get(CLIENT_HEADER):
        return True
    token = headers.get(CSRF_HEADER, b"").decode("latin-1")
    cookie = _cookie(headers.get(b"cookie", b"").decode("latin-1"), CSRF_COOKIE)
    return bool(token and cookie and hmac.compare_digest(token, cookie))


def _cookie(header: str, name: str) -> str:
    for part in header.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return ""


class _TooLarge(Exception):
    pass


def _capped(receive: Callable[[], Awaitable[dict]], limit: int) -> Callable[[], Awaitable[dict]]:
    """Stops a body without (or lying about) Content-Length once it passes ``limit``."""
    seen = 0

    async def wrapped() -> dict:
        nonlocal seen
        message = await receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                raise _TooLarge()
        return message

    return wrapped


async def _refuse(send: Callable, status: int, code: str, message: str) -> None:
    import json

    payload = json.dumps(body(code, message)).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": payload})
