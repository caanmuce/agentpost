from __future__ import annotations

import hashlib
import hmac
import ipaddress

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

SESSION_COOKIE_NAME = "agentpost_session"
_COOKIE_PAYLOAD = "agentpost-authenticated-v1"


def is_loopback_host(host: str) -> bool:
    """Return True if host refers strictly to localhost / loopback."""
    cleaned = host.strip().lower()
    if cleaned in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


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


class TokenAuthMiddleware(BaseHTTPMiddleware):
    """Protects /api/* and /mcp with Bearer auth and Web UI routes with HMAC session cookie."""

    def __init__(self, app, *, api_token: str | None) -> None:
        super().__init__(app)
        self._api_token = api_token

    async def dispatch(self, request: Request, call_next) -> Response:
        if not self._api_token:
            return await call_next(request)

        path = request.url.path
        if path in {"/healthz", "/login"}:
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
