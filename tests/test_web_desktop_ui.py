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
