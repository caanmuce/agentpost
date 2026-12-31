from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from agentpost.config import Settings
from agentpost.core.publications import PublicationCreate, PublicationService
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.web.app import create_app
from agentpost.web.auth import validate_bind_security


def test_remote_bind_without_api_token_raises_unless_allow_insecure_remote():
    validate_bind_security("127.0.0.1", None)
    validate_bind_security("localhost", None)
    validate_bind_security("::1", None)

    with pytest.raises(ValueError, match="AGENTPOST_API_TOKEN"):
        validate_bind_security("0.0.0.0", None)

    validate_bind_security("0.0.0.0", "SYNTHETIC_TOKEN")
    validate_bind_security("0.0.0.0", None, allow_insecure_remote=True)


def test_api_and_mcp_require_bearer_token_when_configured(tmp_path):
    settings = Settings(data_dir=tmp_path / "ap_auth", api_token="SYNTH_SECRET_TOKEN")
    app = create_app(settings, start_worker=False)

    with TestClient(app) as client:
        assert client.get("/api/channels").status_code == 401
        assert client.get("/api/publications").status_code == 401
        assert client.post("/mcp", json={}).status_code == 401

        headers = {"Authorization": "Bearer SYNTH_SECRET_TOKEN"}
        res = client.get("/api/channels", headers=headers)
        assert res.status_code == 200
        assert res.json() == {"channels": []}


def test_web_ui_redirects_to_login_when_token_set_and_sets_httponly_cookie_on_valid_login(tmp_path):
    settings = Settings(data_dir=tmp_path / "ap_login", api_token="SYNTH_SECRET_TOKEN")
    app = create_app(settings, start_worker=False)

    with TestClient(app, follow_redirects=False) as client:
        r_unauth = client.get("/")
        assert r_unauth.status_code == 303
        assert r_unauth.headers["location"] == "/login"

        r_bad = client.post("/login", data={"token": "wrong-token"})
        assert r_bad.status_code == 401

        r_ok = client.post("/login", data={"token": "SYNTH_SECRET_TOKEN"})
        assert r_ok.status_code == 303
        set_cookie = r_ok.headers.get("set-cookie", "")
        assert "HttpOnly" in set_cookie
        assert "SameSite=lax" in set_cookie or "samesite=lax" in set_cookie.lower()

        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "AgentPost" in r_home.text


def test_calendar_channels_and_supporter_banner_render_on_localhost(tmp_path):
    settings = Settings(data_dir=tmp_path / "ap_local", api_token=None)
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    svc.create_channel(
        slug="yt-web",
        platform="youtube",
        adapter_mode="api",
        display_name="Web YouTube",
        credentials_ref="yt-web.json",
    )
    pub = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="web-ep-1",
            channel_slug="yt-web",
            content_type="youtube_long",
            scheduled_at=datetime.now(UTC) + timedelta(days=2),
            timezone="America/Bogota",
            title="Web UI Synthetic Episode",
            description="Synthetic web description",
            video_source="/synthetic/web.mp4",
        )
    )

    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        r_cal = client.get("/")
        assert r_cal.status_code == 200
        assert "Web UI Synthetic Episode" in r_cal.text
        assert "Support AgentPost" in r_cal.text

        r_detail = client.get(f"/publications/{pub.id}")
        assert r_detail.status_code == 200
        assert "Web UI Synthetic Episode" in r_detail.text

        r_ch = client.get("/channels")
        assert r_ch.status_code == 200
        assert "yt-web" in r_ch.text
        assert "Antigravity" in r_ch.text
        assert "Claude Code" in r_ch.text
        assert "Codex" in r_ch.text
        assert "yt-web.json" not in r_ch.text


def test_mcp_post_with_valid_bearer_has_no_redirect_and_invalid_returns_401(tmp_path):
    settings = Settings(data_dir=tmp_path / "ap_mcp_auth", api_token="SYNTH_SECRET_TOKEN")
    app = create_app(settings, start_worker=False)

    with TestClient(app, follow_redirects=False) as client:
        unauth = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            headers={"Host": "127.0.0.1:8765"},
        )
        assert unauth.status_code == 401
        assert "location" not in unauth.headers

        authed = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1.0"},
                },
            },
            headers={
                "Host": "127.0.0.1:8765",
                "Authorization": "Bearer SYNTH_SECRET_TOKEN",
                "Accept": "application/json, text/event-stream",
            },
        )
        assert authed.status_code not in {301, 302, 303, 307, 308, 401}
        assert authed.status_code == 200


def test_login_cookie_respects_configurable_secure_and_samesite(tmp_path):
    settings = Settings(
        data_dir=tmp_path / "ap_cookie",
        api_token="SYNTH_SECRET_TOKEN",
        cookie_secure=True,
        cookie_samesite="strict",
    )
    app = create_app(settings, start_worker=False)

    with TestClient(app, follow_redirects=False) as client:
        r_ok = client.post("/login", data={"token": "SYNTH_SECRET_TOKEN"})
        assert r_ok.status_code == 303
        set_cookie = r_ok.headers.get("set-cookie", "")
        assert "HttpOnly" in set_cookie
        assert "Secure" in set_cookie
        assert "samesite=strict" in set_cookie.lower()
