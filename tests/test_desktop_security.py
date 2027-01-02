from __future__ import annotations

import threading
import time

from fastapi.testclient import TestClient

from agentpost.config import Settings
from agentpost.web.app import create_app
from agentpost.web.auth import is_local_gui_allowed
from agentpost.web.jobs import AuthJobRegistry


def test_localhost_middleware_blocks_dns_rebinding_host_and_cross_origin_post(tmp_path):
    settings = Settings(data_dir=tmp_path / "sec_local", api_token=None)
    app = create_app(settings, start_worker=False)

    with TestClient(
        app, base_url="http://127.0.0.1:8765", follow_redirects=False
    ) as client:
        # Rejects Starlette default 'testserver' Host -> proves testserver is NOT allowlisted
        r_testserver = client.get("/", headers={"Host": "testserver"})
        assert r_testserver.status_code == 403

        # DNS rebinding via forged Host header
        r_evil_host = client.get("/", headers={"Host": "evil.example:8765"})
        assert r_evil_host.status_code == 403

        # Cross-origin POST via Origin header
        r_evil_origin = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_origin.status_code == 403

        # Cross-site POST via Sec-Fetch-Site when Origin is absent
        r_sec_fetch = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert r_sec_fetch.status_code == 403

        # Legitimate same-origin POST on loopback succeeds
        r_ok = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"},
        )
        assert r_ok.status_code == 303


def test_desktop_shutdown_endpoint_absent_without_desktop_mode(tmp_path):
    settings = Settings(data_dir=tmp_path / "no_desktop", api_token=None)
    app = create_app(settings, start_worker=False, desktop_mode=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        res = client.post("/api/desktop/shutdown")
        assert res.status_code == 404


def test_desktop_shutdown_endpoint_requires_ephemeral_token(tmp_path):
    triggered = []
    settings = Settings(data_dir=tmp_path / "yes_desktop", api_token=None)
    app = create_app(
        settings,
        start_worker=False,
        desktop_mode=True,
        shutdown_token="EPHEMERAL_SYNTHETIC_TOKEN",
        on_shutdown_request=lambda: triggered.append(True),
    )

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.post("/api/desktop/shutdown").status_code == 401
        assert (
            client.post(
                "/api/desktop/shutdown",
                headers={"X-AgentPost-Shutdown-Token": "wrong"},
            ).status_code
            == 401
        )
        assert triggered == []

        ok = client.post(
            "/api/desktop/shutdown",
            headers={"X-AgentPost-Shutdown-Token": "EPHEMERAL_SYNTHETIC_TOKEN"},
        )
        assert ok.status_code == 200
        assert triggered == [True]


def test_desktop_shutdown_works_even_when_api_token_is_set(tmp_path):
    settings = Settings(data_dir=tmp_path / "sec_shutdown_tok", api_token="INHERITED_SECRET")
    triggered: list[bool] = []
    app = create_app(
        settings,
        start_worker=False,
        desktop_mode=True,
        shutdown_token="EPHEMERAL_SHUTDOWN_TOK",
        on_shutdown_request=lambda: triggered.append(True),
    )

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        # Wrong shutdown token still gets 401
        bad = client.post(
            "/api/desktop/shutdown",
            headers={"X-AgentPost-Shutdown-Token": "WRONG"},
        )
        assert bad.status_code == 401
        assert triggered == []

        # Valid shutdown token succeeds even without Bearer Authorization
        ok = client.post(
            "/api/desktop/shutdown",
            headers={"X-AgentPost-Shutdown-Token": "EPHEMERAL_SHUTDOWN_TOK"},
        )
        assert ok.status_code == 200
        assert triggered == [True]


def test_auth_job_registry_runs_outside_event_loop_and_supports_cancel():
    registry = AuthJobRegistry(default_timeout_seconds=10.0)
    started = threading.Event()
    saw_cancel = threading.Event()

    def slow_job(cancel_event: threading.Event) -> str:
        started.set()
        if cancel_event.wait(timeout=5.0):
            saw_cancel.set()
            return "canceled"
        return "done"

    job = registry.start("playwright_login", slow_job)
    assert job.status == "running"
    assert started.wait(timeout=2.0)

    assert registry.cancel(job.id) is True
    assert saw_cancel.wait(timeout=2.0)

    # Give worker thread a moment to settle final state
    for _ in range(20):
        cur = registry.get(job.id)
        if cur and cur.status != "running":
            break
        time.sleep(0.02)

    final = registry.get(job.id)
    assert final is not None
    assert final.status == "canceled"


def test_is_local_gui_allowed_respects_agentpost_mode_and_dockerenv(tmp_path, monkeypatch):
    s_local = Settings(data_dir=tmp_path, host="127.0.0.1")
    monkeypatch.delenv("AGENTPOST_MODE", raising=False)
    assert is_local_gui_allowed(s_local, desktop_mode=False, dockerenv_exists=False) is True
    assert is_local_gui_allowed(s_local, desktop_mode=False, dockerenv_exists=True) is False

    monkeypatch.setenv("AGENTPOST_MODE", "docker")
    assert is_local_gui_allowed(s_local, desktop_mode=False, dockerenv_exists=False) is False

    monkeypatch.setenv("AGENTPOST_MODE", "desktop")
    assert is_local_gui_allowed(s_local, desktop_mode=False, dockerenv_exists=True) is True


def test_csrf_blocks_cross_port_localhost_and_cookie_mutations_without_token(tmp_path):
    import re

    # 1. Localhost without api_token: cross-port Origin and mismatched Sec-Fetch-Site must be 403
    s_local = Settings(data_dir=tmp_path / "csrf_local", api_token=None)
    app_local = create_app(s_local, start_worker=False)
    with TestClient(
        app_local, base_url="http://127.0.0.1:8765", follow_redirects=False
    ) as client:
        r_cross_port = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={"Origin": "http://127.0.0.1:3000"},
        )
        assert r_cross_port.status_code == 403

        r_cross_port_ref = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={"Referer": "http://127.0.0.1:3000/page"},
        )
        assert r_cross_port_ref.status_code == 403

        # Origin matches, but Sec-Fetch-Site says cross-site (independent check, no elif bypass)
        r_mixed = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={
                "Origin": "http://127.0.0.1:8765",
                "Sec-Fetch-Site": "cross-site",
            },
        )
        assert r_mixed.status_code == 403

    # 2. With AGENTPOST_API_TOKEN: cookie-authenticated POST without CSRF token must be 403
    s_tok = Settings(data_dir=tmp_path / "csrf_tok", api_token="SYNTH_API_TOKEN")
    app_tok = create_app(s_tok, start_worker=False)
    with TestClient(
        app_tok, base_url="http://127.0.0.1:8765", follow_redirects=False
    ) as client:
        r_login = client.post("/login", data={"token": "SYNTH_API_TOKEN"})
        assert r_login.status_code == 303

        # Missing CSRF token -> 403
        r_no_csrf = client.post("/settings/license", data={"license_key": ""})
        assert r_no_csrf.status_code == 403

        # Extract real CSRF token from rendered page
        page = client.get("/channels")
        assert page.status_code == 200
        m = re.search(r'name="_csrf_token"\s+value="([^"]+)"', page.text)
        assert m is not None
        csrf_val = m.group(1)

        # Cross-port Origin with valid CSRF token -> still 403
        r_bad_origin = client.post(
            "/settings/license",
            data={"license_key": "", "_csrf_token": csrf_val},
            headers={"Origin": "http://127.0.0.1:3000"},
        )
        assert r_bad_origin.status_code == 403

        # Same-origin + valid CSRF token -> succeeds (303)
        r_ok = client.post(
            "/settings/license",
            data={"license_key": "", "_csrf_token": csrf_val},
            headers={"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"},
        )
        assert r_ok.status_code == 303


def test_oauth_local_enforces_uri_allowlists_and_strict_state_validation(tmp_path, monkeypatch):
    import urllib.request

    import pytest

    from agentpost.core.errors import ValidationError
    from agentpost.web.oauth_local import (
        run_cancelable_local_google_oauth,
        validate_client_secrets_json,
        validate_oauth_token_json,
    )

    # 1. URI allowlist enforcement
    with pytest.raises(ValidationError, match="token_uri"):
        validate_client_secrets_json(
            {
                "installed": {
                    "client_id": "synth-id",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "http://169.254.169.254/latest/meta-data/",
                }
            }
        )
    with pytest.raises(ValidationError, match="auth_uri"):
        validate_client_secrets_json(
            {
                "installed": {
                    "client_id": "synth-id",
                    "auth_uri": "https://evil.example/oauth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
        )
    with pytest.raises(ValidationError, match="token_uri"):
        validate_oauth_token_json(
            {
                "client_id": "id",
                "client_secret": "sec",
                "refresh_token": "rt",
                "token_uri": "http://127.0.0.1:9999/steal",
            }
        )

    # Valid Google URIs pass
    validate_client_secrets_json(
        {
            "installed": {
                "client_id": "synth-id",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        }
    )

    # 2. Missing state parameter in callback must raise RuntimeError (no bypass)
    class _FakeFlow:
        def __init__(self, redirect_uri: str):
            self.redirect_uri = redirect_uri
            self.fetched = False

        def authorization_url(self, **_kw):
            return (
                "https://accounts.google.com/o/oauth2/auth?state=EXPECTED_STATE",
                "EXPECTED_STATE",
            )

        def fetch_token(self, code: str):
            self.fetched = True

    def _run_callback(query: str) -> None:
        flow_holder: list[_FakeFlow] = []

        def _from_cfg(_cfg, scopes, redirect_uri):
            f = _FakeFlow(redirect_uri)
            flow_holder.append(f)
            return f

        def _fake_open(_url: str) -> bool:
            def _hit():
                time.sleep(0.05)
                urllib.request.urlopen(f"{flow_holder[0].redirect_uri}?{query}", timeout=2).read()

            threading.Thread(target=_hit, daemon=True).start()
            return True

        monkeypatch.setattr("google_auth_oauthlib.flow.Flow.from_client_config", _from_cfg)
        monkeypatch.setattr("agentpost.web.oauth_local.webbrowser.open", _fake_open)
        run_cancelable_local_google_oauth(
            {"installed": {"client_id": "id"}},
            ["scope"],
            tmp_path / "tok.json",
            cancel_event=threading.Event(),
        )

    with pytest.raises(RuntimeError, match="state mismatch"):
        _run_callback("code=FORGED_NO_STATE")
    with pytest.raises(RuntimeError, match="state mismatch"):
        _run_callback("code=FORGED_BAD_STATE&state=WRONG_STATE")


def test_channel_slug_credentials_ref_validation_and_no_inline_confirm_xss(tmp_path):
    import pytest

    from agentpost.core.errors import ValidationError
    from agentpost.core.publications import PublicationService
    from agentpost.db.engine import create_db_engine, init_db, make_session_factory

    settings = Settings(data_dir=tmp_path / "sec_ch", api_token=None)
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)

    for bad_slug in ["../evil", "ch');alert(1)//", "UPPER", "has space", ".hidden"]:
        with pytest.raises(ValidationError):
            svc.create_channel(
                slug=bad_slug, platform="youtube", adapter_mode="api", display_name="Bad"
            )

    for bad_ref in ["../outside.json", "/etc/passwd", "sub/dir.json", ".."]:
        with pytest.raises(ValidationError):
            svc.create_channel(
                slug="good-slug",
                platform="youtube",
                adapter_mode="api",
                display_name="Good",
                credentials_ref=bad_ref,
            )

    svc.create_channel(
        slug="safe-ch",
        platform="youtube",
        adapter_mode="api",
        display_name="Safe Channel",
        credentials_ref="safe.json",
    )
    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        html = client.get("/channels").text
        assert "onsubmit=" not in html
        assert 'data-confirm="Delete channel safe-ch?"' in html


def test_thumbnail_symlink_to_non_image_returns_404_not_500_and_local_source_blocks_sensitive(
    tmp_path,
):
    from datetime import UTC, datetime

    import pytest

    from agentpost.core.errors import ValidationError
    from agentpost.core.publications import PublicationCreate, PublicationService
    from agentpost.db.engine import create_db_engine, init_db, make_session_factory
    from agentpost.sources.local import LocalFileSource

    media_dir = tmp_path / "media"
    media_dir.mkdir()
    settings = Settings(
        data_dir=tmp_path / "sec_thumb",
        api_token=None,
        allowed_media_dirs=[media_dir],
    )
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    svc.create_channel(slug="yt-sec", platform="youtube", adapter_mode="api", display_name="YT Sec")

    # Symlink with .png suffix pointing to a non-image .txt file -> must NOT raise KeyError 500
    target_txt = media_dir / "plain.txt"
    target_txt.write_text("not an image", encoding="utf-8")
    symlink_png = media_dir / "tricky.png"
    symlink_png.symlink_to(target_txt)

    # Image inside credentials_dir -> must be blocked
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    secret_png = settings.credentials_dir / "secret.png"
    secret_png.write_bytes(png_bytes)

    p_sym = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="sym-thumb",
            channel_slug="yt-sec",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 4, 5, 15, 0, tzinfo=UTC),
            timezone="UTC",
            title="Symlink Thumb",
            video_source=str(media_dir / "v.mp4"),
            thumbnail_source=str(symlink_png),
        )
    )
    p_cred = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="cred-thumb",
            channel_slug="yt-sec",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 4, 6, 15, 0, tzinfo=UTC),
            timezone="UTC",
            title="Cred Thumb",
            video_source=str(media_dir / "v.mp4"),
            thumbnail_source=str(secret_png),
        )
    )

    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.get(f"/publications/{p_sym.id}").status_code == 200
        assert client.get(f"/publications/{p_sym.id}/thumbnail").status_code == 404
        assert client.get(f"/publications/{p_cred.id}/thumbnail").status_code == 404

    # LocalFileSource(settings) must block credentials_dir, data_dir (agentpost.db), and outside
    src = LocalFileSource(settings)
    with pytest.raises(ValidationError):
        src.validate(str(secret_png))
    with pytest.raises(ValidationError):
        src.validate(str(settings.data_dir / "agentpost.db"))
    outside_mp4 = tmp_path / "outside.mp4"
    outside_mp4.write_bytes(b"mp4")
    with pytest.raises(ValidationError, match="AGENTPOST_ALLOWED_MEDIA_DIRS"):
        src.validate(str(outside_mp4))


def test_desktop_tray_endpoints_and_empty_env_shadows_dotenv(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("AGENTPOST_API_TOKEN=DOTENV_TOKEN\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTPOST_API_TOKEN", "")

    settings = Settings(data_dir=tmp_path / "sec_tray")
    assert settings.api_token is None

    triggered: list[bool] = []
    app = create_app(
        settings,
        start_worker=False,
        desktop_mode=True,
        shutdown_token="TRAY_SHUTDOWN_TOK",
        on_shutdown_request=lambda: triggered.append(True),
    )
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        # Tray "Run Queue Now" sends POST without Origin, Referer, Sec-Fetch-Site, or cookies
        run_now = client.post("/api/worker/run-now")
        assert run_now.status_code == 200

        # Tray "Quit" sends POST with X-AgentPost-Shutdown-Token and no browser headers
        shut = client.post(
            "/api/desktop/shutdown",
            headers={"X-AgentPost-Shutdown-Token": "TRAY_SHUTDOWN_TOK"},
        )
        assert shut.status_code == 200
        assert triggered == [True]


