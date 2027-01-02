from __future__ import annotations

import hmac
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from agentpost.config import set_secure_file_permissions
from agentpost.core.errors import ValidationError

MAX_CREDENTIAL_UPLOAD_BYTES = 256 * 1024  # 256 KB

ALLOWED_GOOGLE_AUTH_URIS = frozenset(
    {
        "https://accounts.google.com/o/oauth2/auth",
        "https://accounts.google.com/o/oauth2/v2/auth",
    }
)
ALLOWED_GOOGLE_TOKEN_URIS = frozenset(
    {
        "https://oauth2.googleapis.com/token",
        "https://www.googleapis.com/oauth2/v4/token",
        "https://accounts.google.com/o/oauth2/token",
    }
)


def parse_uploaded_json(raw_bytes: bytes, *, label: str) -> dict[str, Any]:
    """Validate upload byte size and parse a JSON object."""
    if not raw_bytes:
        raise ValidationError(f"{label} file is empty.")
    if len(raw_bytes) > MAX_CREDENTIAL_UPLOAD_BYTES:
        raise ValidationError(
            f"{label} exceeds maximum size of {MAX_CREDENTIAL_UPLOAD_BYTES // 1024} KB."
        )
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"{label} is not valid UTF-8 JSON.") from exc
    if not isinstance(parsed, dict):
        raise ValidationError(f"{label} must be a JSON object.")
    return parsed


def _validate_google_uri(
    raw: Any, *, field_name: str, allowed: frozenset[str]
) -> None:
    if raw is None:
        return
    uri = str(raw).strip()
    if uri not in allowed:
        raise ValidationError(
            f"Unsupported Google OAuth {field_name}: {uri!r}. "
            "Only official Google OAuth endpoints are permitted."
        )


def validate_oauth_token_json(data: dict[str, Any]) -> None:
    """Validate minimal fields required for an authorized Google OAuth token.json."""
    has_token = bool(data.get("token") or data.get("refresh_token"))
    has_client = bool(data.get("client_id") and data.get("client_secret"))
    if not (has_token and has_client):
        raise ValidationError(
            "Invalid token.json: expected 'client_id', 'client_secret', and 'token' or "
            "'refresh_token'."
        )
    _validate_google_uri(
        data.get("token_uri"), field_name="token_uri", allowed=ALLOWED_GOOGLE_TOKEN_URIS
    )


def validate_service_account_json(data: dict[str, Any]) -> str:
    """Validate minimal fields for a Google Service Account key and return client_email."""
    if data.get("type") != "service_account":
        raise ValidationError("Expected 'type': 'service_account'.")
    client_email = str(data.get("client_email") or "").strip()
    private_key = str(data.get("private_key") or "").strip()
    if not client_email or "@" not in client_email or not private_key:
        raise ValidationError(
            "Invalid Service Account JSON: missing 'client_email' or 'private_key'."
        )
    _validate_google_uri(
        data.get("token_uri"), field_name="token_uri", allowed=ALLOWED_GOOGLE_TOKEN_URIS
    )
    return client_email


def validate_client_secrets_json(data: dict[str, Any]) -> None:
    """Validate minimal fields for a Google OAuth client_secret.json."""
    section = data.get("installed") or data.get("web")
    if not isinstance(section, dict) or not section.get("client_id"):
        raise ValidationError(
            "Invalid client_secret.json: expected an 'installed' or 'web' section with 'client_id'."
        )
    _validate_google_uri(
        section.get("auth_uri"), field_name="auth_uri", allowed=ALLOWED_GOOGLE_AUTH_URIS
    )
    _validate_google_uri(
        section.get("token_uri"), field_name="token_uri", allowed=ALLOWED_GOOGLE_TOKEN_URIS
    )


def run_cancelable_local_google_oauth(
    client_config: dict[str, Any],
    scopes: list[str],
    dest_token_path: Path,
    *,
    cancel_event: threading.Event,
) -> str:
    """Run a local loopback OAuth callback server that polls cancel_event every 0.5s."""
    from google_auth_oauthlib.flow import Flow

    validate_client_secrets_json(client_config)
    captured: dict[str, str | None] = {"code": None, "error": None, "state": None}

    class _CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            captured["code"] = (qs.get("code") or [None])[0]
            captured["error"] = (qs.get("error") or [None])[0]
            captured["state"] = (qs.get("state") or [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<html><body><h2>Authorization received</h2>"
                b"<p>You can close this tab and return to AgentPost.</p></body></html>"
            )

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    server.timeout = 0.5
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/"

    flow = Flow.from_client_config(client_config, scopes=scopes, redirect_uri=redirect_uri)
    auth_url, expected_state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    if not str(auth_url).startswith("https://accounts.google.com/o/oauth2/"):
        server.server_close()
        raise ValidationError(f"Refusing to open non-Google OAuth URL: {auth_url!r}")
    webbrowser.open(auth_url)

    try:
        while captured["code"] is None and captured["error"] is None:
            if cancel_event.is_set():
                return "Google OAuth canceled."
            server.handle_request()
    finally:
        server.server_close()

    if captured["error"]:
        raise RuntimeError(f"Google OAuth returned error: {captured['error']}")
    if not captured["state"] or not hmac.compare_digest(captured["state"], expected_state):
        raise RuntimeError("Google OAuth state mismatch.")

    flow.fetch_token(code=captured["code"])
    creds = flow.credentials
    dest_token_path.parent.mkdir(parents=True, exist_ok=True)
    dest_token_path.write_text(str(creds.to_json()), encoding="utf-8")
    set_secure_file_permissions(dest_token_path)
    return "Google OAuth completed and credentials saved."
