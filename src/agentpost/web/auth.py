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
CSRF_FORM_FIELD = "_csrf_token"
CSRF_HEADER_NAME = "x-csrf-token"
_COOKIE_PAYLOAD = "agentpost-authenticated-v1"
_CSRF_PAYLOAD = "agentpost-csrf-v1"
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


def _parse_host_and_port(host_header: str, default_scheme: str) -> tuple[str, int] | None:
    raw = host_header.strip()
    if not raw:
        return None
    scheme = default_scheme.lower()
    parsed = urlparse(f"{scheme}://{raw}")
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    return hostname, effective_port


def _is_same_origin(url_value: str, request: Request) -> bool:
    """Return True iff url_value matches request's exact scheme, hostname, and effective port."""
    raw = url_value.strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        return False
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    effective_port = port if port is not None else (443 if scheme == "https" else 80)

    req_scheme = (request.url.scheme or "http").lower()
    host_info = _parse_host_and_port(request.headers.get("host", ""), req_scheme)
    if host_info is None:
        return False
    req_host, req_port = host_info
    return scheme == req_scheme and hostname == req_host and effective_port == req_port


def validate_csrf_headers(request: Request) -> str | None:
    """Independently validate Origin, Referer, and Sec-Fetch-Site against the request Host."""
    origin = request.headers.get("origin")
    if origin is not None and not _is_same_origin(origin, request):
        return "Cross-origin request blocked"

    referer = request.headers.get("referer")
    if referer is not None and not _is_same_origin(referer, request):
        return "Cross-origin referer blocked"

    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
        return f"Cross-site request blocked ({sec_fetch_site})"

    return None


def make_csrf_token(secret: str) -> str:
    sig = hmac.new(
        secret.encode("utf-8"),
        _CSRF_PAYLOAD.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{_CSRF_PAYLOAD}.{sig}"


def verify_csrf_token(provided: str | None, secret: str) -> bool:
    if not provided or not secret:
        return False
    expected = make_csrf_token(secret)
    return hmac.compare_digest(provided.strip(), expected)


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
            err = validate_csrf_headers(request)
            if err is not None:
                return JSONResponse(status_code=403, content={"detail": err})

        return await call_next(request)


class TokenAuthMiddleware(BaseHTTPMiddleware):
    """Protects /api/* and /mcp with Bearer auth and Web UI routes with HMAC session cookie."""

    def __init__(
        self,
        app,
        *,
        api_token: str | None,
        desktop_mode: bool = False,
    ) -> None:
        super().__init__(app)
        self._api_token = api_token
        self._desktop_mode = desktop_mode

    async def dispatch(self, request: Request, call_next) -> Response:
        if not self._api_token:
            return await call_next(request)

        path = request.url.path
        if path in {"/healthz", "/login"} or path.startswith("/static/"):
            return await call_next(request)

        if self._desktop_mode and path == "/api/desktop/shutdown":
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
        if has_bearer:
            return await call_next(request)
        if verify_session_cookie_value(cookie_val, self._api_token):
            if request.method.upper() in _MUTATING_METHODS:
                err = validate_csrf_headers(request)
                if err is not None:
                    return JSONResponse(status_code=403, content={"detail": err})
            return await call_next(request)

        return RedirectResponse(url="/login", status_code=303)
