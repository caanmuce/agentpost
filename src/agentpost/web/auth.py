from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
from pathlib import Path
from urllib.parse import urlparse

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from agentpost.config import Settings

SESSION_COOKIE_NAME = "agentpost_session"
SHUTDOWN_TOKEN_HEADER = "x-agentpost-shutdown-token"
_COOKIE_PAYLOAD = "agentpost-authenticated-v1"
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def is_loopback_host(host: str) -> bool:
    """Return True if host refers strictly to localhost / loopback."""
    cleaned = host.strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if cleaned in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def _extract_hostname(host_or_url: str, *, is_url: bool = False) -> str:
    raw = host_or_url.strip()
    if not raw:
        return ""
    if is_url:
        parsed = urlparse(raw)
        return (parsed.hostname or "").lower()
    parsed = urlparse(f"http://{raw}")
    return (parsed.hostname or "").lower()


def is_local_gui_allowed(
    settings: Settings,
    *,
    desktop_mode: bool = False,
    dockerenv_exists: bool | None = None,
) -> bool:
    """Return True when interactive local-browser auth/setup actions are safe to enable.

    Respects explicit ``AGENTPOST_MODE`` (``desktop``/``local`` vs ``docker``/``headless``),
    container detection (``/.dockerenv``), and loopback host binding.
    """
    if desktop_mode:
        return True
    mode_env = os.environ.get("AGENTPOST_MODE", "").strip().lower()
    if mode_env in {"desktop", "local"}:
        return True
    if mode_env in {"docker", "headless", "remote"}:
        return False
    in_docker = Path("/.dockerenv").exists() if dockerenv_exists is None else dockerenv_exists
    if in_docker:
        return False
    return is_loopback_host(settings.host)


def validate_bind_security(
    host: str,
    api_token: str | None,
    *,
    allow_insecure_remote: bool = False,
) -> None:
    """Refuse non-loopback bind unless AGENTPOST_API_TOKEN is set or explicitly overridden."""
    if is_loopback_host(host):
        return
    if api_token and api_token.strip():
        return
    if allow_insecure_remote:
        return
    raise ValueError(
        f"Refusing to bind to non-loopback address {host!r} without AGENTPOST_API_TOKEN. "
        "Set AGENTPOST_API_TOKEN or pass --allow-insecure-remote explicitly."
    )


def make_session_cookie_value(api_token: str) -> str:
    sig = hmac.new(
        api_token.encode("utf-8"),
        _COOKIE_PAYLOAD.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{_COOKIE_PAYLOAD}.{sig}"


def verify_session_cookie_value(cookie_value: str | None, api_token: str) -> bool:
    if not cookie_value:
        return False
    expected = make_session_cookie_value(api_token)
    return hmac.compare_digest(cookie_value, expected)


def verify_bearer_token(auth_header: str | None, api_token: str) -> bool:
    if not auth_header:
        return False
    parts = auth_header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    return hmac.compare_digest(parts[1].strip(), api_token)


def verify_shutdown_token(provided: str | None, expected: str | None) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.strip(), expected.strip())


class LocalhostSecurityMiddleware(BaseHTTPMiddleware):
    """Guards unauthenticated localhost / desktop servers against DNS rebinding and CSRF."""

    def __init__(self, app, *, enabled: bool) -> None:
        super().__init__(app)
        self._enabled = enabled

    async def dispatch(self, request: Request, call_next) -> Response:
        if not self._enabled:
            return await call_next(request)

        host_header = request.headers.get("host", "")
        hostname = _extract_hostname(host_header, is_url=False)
        if not is_loopback_host(hostname):
            return JSONResponse(
                status_code=403,
                content={"detail": "Forbidden Host header for local/desktop server"},
            )

        if request.method.upper() in _MUTATING_METHODS:
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()

            if origin:
                origin_host = _extract_hostname(origin, is_url=True)
                if not is_loopback_host(origin_host):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Cross-origin request blocked"},
                    )
            elif referer:
                ref_host = _extract_hostname(referer, is_url=True)
                if not is_loopback_host(ref_host):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "Cross-origin referer blocked"},
                    )
            elif sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
                return JSONResponse(
                    status_code=403,
                    content={"detail": f"Cross-site request blocked ({sec_fetch_site})"},
                )

        return await call_next(request)


class TokenAuthMiddleware(BaseHTTPMiddleware):
    """Protects /api/* and /mcp with Bearer auth and Web UI routes with HMAC session cookie."""

    def __init__(self, app, *, api_token: str | None) -> None:
        super().__init__(app)
        self._api_token = api_token

    async def dispatch(self, request: Request, call_next) -> Response:
        if not self._api_token:
            return await call_next(request)

        path = request.url.path
        if path in {"/healthz", "/login"} or path.startswith("/static/"):
            return await call_next(request)

        auth_header = request.headers.get("authorization")
        has_bearer = verify_bearer_token(auth_header, self._api_token)

        if path.startswith("/api/") or path == "/api" or path.startswith("/mcp"):
            if not has_bearer:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Missing or invalid Bearer token"},
                )
            return await call_next(request)

        cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
        if has_bearer or verify_session_cookie_value(cookie_val, self._api_token):
            return await call_next(request)

        return RedirectResponse(url="/login", status_code=303)
