from __future__ import annotations

import json

from fastapi.testclient import TestClient

from agentpost.config import Settings
from agentpost.core.publications import PublicationService
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.web.app import create_app


def test_calendar_shows_onboarding_when_no_channels_and_worker_bar(tmp_path):
    settings = Settings(data_dir=tmp_path / "ui_onboard", api_token=None)
    app = create_app(settings, start_worker=False)

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        res = client.get("/")
        assert res.status_code == 200
        assert "Get Started" in res.text
        assert "Run Queue Now" in res.text
        assert "/publications/new" in res.text
        assert "/import" in res.text


def test_worker_run_now_endpoint_executes_dry_run_and_returns_summary(tmp_path):
    settings = Settings(data_dir=tmp_path / "ui_worker", api_token=None)
    app = create_app(settings, start_worker=False)

    with TestClient(app, base_url="http://127.0.0.1:8765", follow_redirects=False) as client:
        from urllib.parse import unquote_plus

        res = client.post("/worker/run-now", data={"dry_run": "1"})
        assert res.status_code == 303
        assert "processed=0" in unquote_plus(res.headers["location"])

        api_res = client.post("/api/worker/run-now?dry_run=true")
        assert api_res.status_code == 200
        body = api_res.json()
        assert body["processed"] == 0
        assert "recovered_stale_uploading" in body


def test_new_publication_form_creates_publication_even_outside_mcp_allowed_media_dirs(tmp_path):
    mcp_only = tmp_path / "mcp_only"
    mcp_only.mkdir()
    picked_dir = tmp_path / "picked_by_user"
    picked_dir.mkdir()
    video = picked_dir / "ep.mp4"
    video.write_bytes(b"synthetic-mp4")

    settings = Settings(
        data_dir=tmp_path / "ui_new_pub",
        api_token=None,
        allowed_media_dirs=[mcp_only],
    )
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    PublicationService(sf).create_channel(
        slug="yt-ui",
        platform="youtube",
        adapter_mode="playwright",
        display_name="YT UI",
    )

    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765", follow_redirects=False) as client:
        form_get = client.get("/publications/new")
        assert form_get.status_code == 200
        assert "yt-ui" in form_get.text

        xss_title = "<script>alert('xss')</script> Episode 1"
        res = client.post(
            "/publications/new",
            data={
                "channel_slug": "yt-ui",
                "content_type": "youtube_long",
                "title": xss_title,
                "description": "Synthetic description",
                "scheduled_local": "2027-04-01T16:00",
                "tags": "tag1, tag2",
                "hashtags": "#demo",
                "video_source": str(video),
                "privacy": "public",
                "status": "scheduled",
            },
        )
        assert res.status_code == 303
        detail_url = res.headers["location"]
        assert detail_url.startswith("/publications/")

        detail = client.get(detail_url)
        assert detail.status_code == 200
        assert "<script>alert('xss')</script>" not in detail.text
        assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in detail.text


def test_visual_import_dry_run_and_commit_cleans_temp_file(tmp_path):
    settings = Settings(data_dir=tmp_path / "ui_import", api_token=None)
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    svc.create_channel(
        slug="yt-imp",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Imp",
    )

    payload = json.dumps(
        [
            {
                "idempotency_key": "ui-imp-1",
                "channel_slug": "yt-imp",
                "content_type": "youtube_long",
                "scheduled_at": "2027-05-01T16:00:00-05:00",
                "timezone": "America/Bogota",
                "title": "Imported From Web UI",
                "description": "Desc",
                "video_source": "/synthetic/video.mp4",
            }
        ]
    ).encode("utf-8")

    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.get("/import").status_code == 200

        dry = client.post(
            "/import",
            data={"fmt": "json", "mode": "dry_run"},
            files={"schedule_file": ("schedule.json", payload, "application/json")},
        )
        assert dry.status_code == 200
        assert "Dry-Run" in dry.text
        assert svc.list_publications() == []

        commit = client.post(
            "/import",
            data={"fmt": "json", "mode": "commit"},
            files={"schedule_file": ("schedule.json", payload, "application/json")},
        )
        assert commit.status_code == 200
        assert "Committed" in commit.text
        pubs = svc.list_publications()
        assert len(pubs) == 1
        assert pubs[0].title == "Imported From Web UI"


def test_channel_add_tiktok_auth_and_guarded_delete_via_ui(tmp_path):
    settings = Settings(data_dir=tmp_path / "ui_ch", api_token=None)
    app = create_app(settings, start_worker=False)

    with TestClient(app, base_url="http://127.0.0.1:8765", follow_redirects=False) as client:
        r_add = client.post(
            "/channels/add",
            data={
                "slug": "tt-creator",
                "platform": "tiktok",
                "adapter_mode": "api",
                "display_name": "Creator TikTok",
                "publish_mode": "inbox",
            },
        )
        assert r_add.status_code == 303

        r_auth = client.post(
            "/channels/tt-creator/auth/tiktok",
            data={"access_token": "SYNTH_TT_SECRET_999"},
        )
        assert r_auth.status_code == 303
        cred_file = settings.credentials_dir / "tt-creator.json"
        assert cred_file.is_file()

        page = client.get("/channels")
        assert page.status_code == 200
        assert "SYNTH_TT_SECRET_999" not in page.text
        assert "Connected" in page.text

        r_del = client.post("/channels/tt-creator/delete")
        assert r_del.status_code == 303
        assert not cred_file.exists()


def test_local_only_auth_endpoints_return_400_when_remote_and_docker_uploads_work(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("AGENTPOST_MODE", "docker")
    settings = Settings(data_dir=tmp_path / "ui_docker", host="0.0.0.0", api_token="DOCKER_TOK")
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    PublicationService(sf).create_channel(
        slug="yt-docker",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Docker",
        credentials_ref="yt-docker.json",
    )
    app = create_app(settings, start_worker=False)
    headers = {"Authorization": "Bearer DOCKER_TOK"}

    with TestClient(
        app, base_url="http://127.0.0.1:8765", follow_redirects=False
    ) as client:
        r_pw = client.post("/channels/yt-docker/auth/playwright", headers=headers)
        assert r_pw.status_code == 400
        assert client.post("/setup/playwright-install", headers=headers).status_code == 400

        # Invalid JSON / missing fields rejected with 400
        bad_tok = client.post(
            "/channels/yt-docker/auth/youtube-token",
            headers=headers,
            files={"token_file": ("bad.json", b'{"foo":"bar"}', "application/json")},
        )
        assert bad_tok.status_code == 400

        # Valid YouTube token.json upload succeeds and writes credentials
        valid_tok_bytes = json.dumps(
            {
                "token": "SYNTH_ACCESS",
                "refresh_token": "SYNTH_REFRESH",
                "client_id": "synth-client",
                "client_secret": "synth-secret",
            }
        ).encode("utf-8")
        ok_tok = client.post(
            "/channels/yt-docker/auth/youtube-token",
            headers=headers,
            files={"token_file": ("token.json", valid_tok_bytes, "application/json")},
        )
        assert ok_tok.status_code == 303
        assert (settings.credentials_dir / "yt-docker.json").is_file()

        # Service Account Drive upload succeeds and reminds user to share folder with client_email
        sa_bytes = json.dumps(
            {
                "type": "service_account",
                "client_email": "bot@synthetic-project.iam.gserviceaccount.com",
                "private_key": "-----BEGIN PRIVATE KEY-----\nSYNTH\n-----END PRIVATE KEY-----\n",
            }
        ).encode("utf-8")
        ok_drive = client.post(
            "/auth/drive",
            headers=headers,
            files={"credentials_file": ("sa.json", sa_bytes, "application/json")},
        )
        assert ok_drive.status_code == 303
        assert "bot%40synthetic-project.iam.gserviceaccount.com" in ok_drive.headers["location"]
        assert (settings.credentials_dir / "gdrive_service_account.json").is_file()


def test_mcp_snippets_adapt_for_desktop_ephemeral_mount_and_non_default_port(tmp_path, monkeypatch):
    # 1. Fixed desktop sidecar path
    monkeypatch.setenv("AGENTPOST_SIDECAR_PATH", "/opt/agentpost/agentpost-sidecar")
    settings1 = Settings(data_dir=tmp_path / "mcp_fixed", port=8765, api_token=None)
    app1 = create_app(settings1, start_worker=False, desktop_mode=True)
    with TestClient(app1, base_url="http://127.0.0.1:8765") as client:
        html = client.get("/channels").text
        assert "/opt/agentpost/agentpost-sidecar" in html

    # 2. Ephemeral AppImage mount + non-default port 54321
    monkeypatch.setenv(
        "AGENTPOST_SIDECAR_PATH", "/tmp/.mount_AgentPost123/usr/bin/agentpost-sidecar"
    )
    settings2 = Settings(data_dir=tmp_path / "mcp_ephem", port=54321, api_token=None)
    app2 = create_app(settings2, start_worker=False, desktop_mode=True)
    with TestClient(app2, base_url="http://127.0.0.1:54321") as client:
        html = client.get("/channels").text
        assert "http://127.0.0.1:54321/mcp" in html
        assert "ephemeral" in html.lower() or "appimage" in html.lower()
        assert "54321" in html


def test_preferences_form_updates_sqlite_timezone_and_headless(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTPOST_TIMEZONE", raising=False)
    settings = Settings(data_dir=tmp_path / "ui_prefs", api_token=None)
    app = create_app(settings, start_worker=False)

    with TestClient(app, base_url="http://127.0.0.1:8765", follow_redirects=False) as client:
        res = client.post(
            "/settings/preferences",
            data={"timezone": "Europe/Madrid", "playwright_headless": "1"},
        )
        assert res.status_code == 303

        page = client.get("/channels")
        assert page.status_code == 200
        assert "Europe/Madrid" in page.text


def test_static_assets_serve_offline_even_when_api_token_enabled(tmp_path):
    settings = Settings(data_dir=tmp_path / "ui_static", api_token="SECRET_TOK")
    app = create_app(settings, start_worker=False)

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        css = client.get("/static/css/app.css")
        assert css.status_code == 200
        assert "--bg-app" in css.text

        js = client.get("/static/js/app.js")
        assert js.status_code == 200
        assert "agentpost_calendar_view" in js.text

        login_page = client.get("/login")
        assert login_page.status_code == 200
        assert "/static/css/app.css" in login_page.text
        assert "unpkg.com" not in login_page.text


def test_calendar_month_and_platform_filters_and_html_404(tmp_path):
    settings = Settings(data_dir=tmp_path / "ui_cal_grid", api_token=None)
    app = create_app(settings, start_worker=False)

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        client.post(
            "/channels/add",
            data={"display_name": "YT Main", "platform": "youtube", "adapter_mode": "api"},
        )
        client.post(
            "/channels/add",
            data={"display_name": "TT Clips", "platform": "tiktok", "adapter_mode": "playwright"},
        )
        client.post(
            "/publications/new",
            data={
                "channel_slug": "yt-main",
                "content_type": "youtube_long",
                "title": "YouTube Grid Video",
                "scheduled_local": "2027-02-14T10:00",
                "video_source": "/synthetic/yt.mp4",
            },
        )
        client.post(
            "/publications/new",
            data={
                "channel_slug": "tt-clips",
                "content_type": "tiktok",
                "title": "TikTok Grid Video",
                "scheduled_local": "2027-02-14T12:00",
                "video_source": "/synthetic/tt.mp4",
            },
        )

        yt_only = client.get("/?month=2027-02&platform=youtube")
        assert yt_only.status_code == 200
        assert "February 2027" in yt_only.text
        assert "YouTube Grid Video" in yt_only.text
        assert "TikTok Grid Video" not in yt_only.text

        html_404 = client.get("/publications/does-not-exist", headers={"Accept": "text/html"})
        assert html_404.status_code == 404
        assert "Page or publication not found" in html_404.text

        api_404 = client.get("/api/publications/does-not-exist", headers={"Accept": "text/html"})
        assert api_404.status_code == 404
        assert "detail" in api_404.json()


def test_calendar_week_view_human_labels_and_quick_add_prefill(tmp_path):
    from datetime import UTC, datetime

    from agentpost.core.publications import PublicationCreate
    from agentpost.db.models import Publication

    settings = Settings(data_dir=tmp_path / "ui_week_ux", api_token=None)
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    svc.create_channel(
        slug="yt-week", platform="youtube", adapter_mode="api", display_name="YT Week"
    )
    svc.create_channel(
        slug="tt-week", platform="tiktok", adapter_mode="playwright", display_name="TT Week"
    )

    p1 = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="week-yt-review",
            channel_slug="yt-week",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 2, 10, 14, 0, tzinfo=UTC),
            timezone="UTC",
            title="Deep Dive Into Self Hosted Video Automation",
            description="Long form tutorial",
            video_source="/synthetic/ep1.mp4",
            status="scheduled",
        )
    )
    p2 = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="week-tt-pub",
            channel_slug="tt-week",
            content_type="tiktok",
            scheduled_at=datetime(2027, 2, 11, 18, 30, tzinfo=UTC),
            timezone="UTC",
            title="Quick Studio Setup Clip",
            description="Caption",
            video_source="/synthetic/tt1.mp4",
            status="scheduled",
        )
    )
    with sf() as db:
        db.get(Publication, p1.id).status = "needs_review"
        db.get(Publication, p2.id).status = "published"
        db.commit()

    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        res = client.get("/?week=2027-02-10")
        assert res.status_code == 200
        # Week view range & full titles
        assert "Feb 8 – Feb 14, 2027" in res.text
        assert 'id="calendar-week-view"' in res.text
        assert "Deep Dive Into Self Hosted Video Automation" in res.text
        # Quick-add day link
        assert "/publications/new?date=2027-02-10" in res.text
        # Human-readable labels instead of raw snake_case in UI text
        assert "Needs review" in res.text
        assert "Scheduled (remote)" in res.text
        assert '<span class="list-pub-type">Long</span>' in res.text
        assert '<span class="list-pub-type">TikTok</span>' in res.text
        # Run Queue Now uses secondary button (single primary CTA rule)
        assert 'btn-secondary btn-xs">\n      <svg' in res.text
        assert "Run Queue Now" in res.text

        # ?date=YYYY-MM-DD prefills scheduled_local and includes live preview widget
        new_res = client.get("/publications/new?date=2027-03-10")
        assert new_res.status_code == 200
        assert 'value="2027-03-10T09:00"' in new_res.text
        assert "data-video-preview" in new_res.text
        assert 'id="preview-youtube-long"' in new_res.text
        assert 'id="preview-vertical-box"' in new_res.text


def test_publication_thumbnail_endpoint_serves_local_png_and_rejects_unsafe_or_missing(tmp_path):
    from datetime import UTC, datetime

    from agentpost.core.publications import PublicationCreate

    # Minimal 1x1 valid PNG bytes
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    thumb_png = tmp_path / "cover.png"
    thumb_png.write_bytes(png_bytes)
    non_image = tmp_path / "notes.txt"
    non_image.write_text("not an image", encoding="utf-8")

    settings = Settings(data_dir=tmp_path / "ui_thumb", api_token=None)
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    svc.create_channel(
        slug="yt-thumb", platform="youtube", adapter_mode="api", display_name="YT Thumb"
    )

    pub_ok = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="thumb-ok",
            channel_slug="yt-thumb",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 4, 2, 15, 0, tzinfo=UTC),
            timezone="UTC",
            title="Thumbnail Preview Video",
            description="Has real local thumbnail",
            video_source="/synthetic/ok.mp4",
            thumbnail_source=str(thumb_png),
        )
    )
    pub_txt = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="thumb-txt",
            channel_slug="yt-thumb",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 4, 3, 15, 0, tzinfo=UTC),
            timezone="UTC",
            title="Non Image Thumbnail",
            video_source="/synthetic/txt.mp4",
            thumbnail_source=str(non_image),
        )
    )
    pub_drive = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="thumb-drive",
            channel_slug="yt-thumb",
            content_type="youtube_short",
            scheduled_at=datetime(2027, 4, 4, 15, 0, tzinfo=UTC),
            timezone="UTC",
            title="Drive Thumbnail",
            video_source="gdrive://VIDEO_123",
            thumbnail_source="gdrive://THUMB_123",
        )
    )

    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        ok_resp = client.get(f"/publications/{pub_ok.id}/thumbnail")
        assert ok_resp.status_code == 200
        assert ok_resp.headers["content-type"] == "image/png"
        assert ok_resp.content == png_bytes

        detail = client.get(f"/publications/{pub_ok.id}")
        assert detail.status_code == 200
        assert f'src="/publications/{pub_ok.id}/thumbnail"' in detail.text
        assert "Upload preview" in detail.text

        assert client.get(f"/publications/{pub_txt.id}/thumbnail").status_code == 404
        assert client.get(f"/publications/{pub_drive.id}/thumbnail").status_code == 404
        assert client.get("/publications/nonexistent/thumbnail").status_code == 404


def test_mcp_snippets_escape_windows_paths_and_detect_ephemeral_mounts(tmp_path, monkeypatch):
    import html as html_lib
    import re
    import tomllib
    from pathlib import Path

    win_path = r"C:\Program Files\AgentPost\agentpost-sidecar.exe"
    monkeypatch.setenv("AGENTPOST_SIDECAR_PATH", win_path)
    settings = Settings(data_dir=tmp_path / "ui_win_mcp", api_token=None)
    app = create_app(settings, start_worker=False, desktop_mode=True)

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        res = client.get("/channels")
        assert res.status_code == 200

        m_ag = re.search(r'<code id="mcp-code-ag">(.*?)</code>', res.text, re.DOTALL)
        assert m_ag is not None
        ag_json = json.loads(html_lib.unescape(m_ag.group(1)))
        assert ag_json["mcpServers"]["agentpost"]["command"] == win_path

        m_codex = re.search(r'<code id="mcp-code-codex">(.*?)</code>', res.text, re.DOTALL)
        assert m_codex is not None
        codex_toml = tomllib.loads(html_lib.unescape(m_codex.group(1)))
        assert codex_toml["mcp_servers"]["agentpost"]["command"] == win_path

        m_claude = re.search(r'<code id="mcp-code-claude">(.*?)</code>', res.text, re.DOTALL)
        assert m_claude is not None
        claude_cmd = html_lib.unescape(m_claude.group(1))
        assert f'"{win_path}"' in claude_cmd

        # macOS App Translocation and non-/tmp AppImage mount points must be treated as ephemeral
        for eph_path in (
            "/private/var/folders/xx/AppTranslocation/1234/d/AgentPost.app/Contents/MacOS/agentpost-sidecar",
            "/var/tmp/.mount_AgentPostXYZ/usr/bin/agentpost-sidecar",
        ):
            monkeypatch.setenv("AGENTPOST_SIDECAR_PATH", eph_path)
            res_eph = client.get("/channels")
            assert res_eph.status_code == 200
            assert "Ephemeral AppImage/DMG mount detected" in res_eph.text

    # pyproject.toml must declare tzdata for Windows installs (AUD-13)
    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    pyproject_data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    deps = pyproject_data["project"]["dependencies"]
    assert any("tzdata" in d and "win32" in d for d in deps)


def test_job_status_html_uses_notice_class_and_app_js_polls_root_element(tmp_path, monkeypatch):
    import threading
    from pathlib import Path

    gate = threading.Event()

    def _fake_install(cancel_event=None):
        gate.wait(timeout=3.0)
        return "ok"

    monkeypatch.setattr("agentpost.adapters.youtube_pw.install_playwright_chromium", _fake_install)
    settings = Settings(data_dir=tmp_path / "ui_job_poll", api_token=None)
    app = create_app(settings, start_worker=False, desktop_mode=True)

    try:
        with TestClient(
            app, base_url="http://127.0.0.1:8765", follow_redirects=False
        ) as client:
            start = client.post("/setup/playwright-install")
            assert start.status_code == 303
            loc = start.headers["location"]
            job_id = loc.split("job_id=", 1)[1]

            frag = client.get(f"/jobs/{job_id}", headers={"Accept": "text/html"})
            assert frag.status_code == 200
            assert 'class="notice"' in frag.text
            assert 'class="alert"' not in frag.text
            assert 'name="_csrf_token"' in frag.text
            assert f'hx-get="/jobs/{job_id}"' in frag.text
    finally:
        gate.set()

    app_js = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "agentpost"
        / "web"
        / "static"
        / "js"
        / "app.js"
    ).read_text(encoding="utf-8")
    assert '.matches("[hx-get][hx-trigger]")' in app_js



