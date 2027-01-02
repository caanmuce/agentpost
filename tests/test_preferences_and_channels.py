from __future__ import annotations

import logging
import sys
from datetime import UTC, datetime, timedelta

import pytest

from agentpost.config import Settings
from agentpost.core.errors import ConflictError, ValidationError
from agentpost.core.preferences import PreferencesService
from agentpost.core.publications import PublicationCreate, PublicationService
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.db.models import Publication
from agentpost.resources import get_alembic_ini_path, get_migrations_dir, get_templates_dir


def test_resources_resolve_meipass_when_frozen(tmp_path, monkeypatch):
    bundle_root = tmp_path / "meipass"
    tpl_dir = bundle_root / "agentpost" / "web" / "templates"
    mig_dir = bundle_root / "agentpost" / "db" / "migrations"
    tpl_dir.mkdir(parents=True)
    mig_dir.mkdir(parents=True)
    ini_file = bundle_root / "alembic.ini"
    ini_file.write_text("[alembic]\n", encoding="utf-8")

    monkeypatch.setattr(sys, "_MEIPASS", str(bundle_root), raising=False)

    assert get_templates_dir() == tpl_dir
    assert get_migrations_dir() == mig_dir
    assert get_alembic_ini_path() == ini_file


def test_timezone_precedence_env_over_sqlite_over_os_over_utc(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTPOST_TIMEZONE", raising=False)
    engine = create_db_engine(f"sqlite:///{tmp_path}/prefs.db")
    init_db(engine)
    sf = make_session_factory(engine)
    settings = Settings(data_dir=tmp_path)

    # 1. No env, no SQLite, no OS tz -> falls back to UTC
    prefs_utc = PreferencesService(settings, sf, os_tz_detector=lambda: None)
    eff1 = prefs_utc.get_effective()
    assert eff1.timezone == "UTC"
    assert eff1.timezone_source == "default"

    # 2. OS tz detected -> returns OS tz
    prefs_os = PreferencesService(settings, sf, os_tz_detector=lambda: "Europe/Madrid")
    eff2 = prefs_os.get_effective()
    assert eff2.timezone == "Europe/Madrid"
    assert eff2.timezone_source == "os"

    # 3. SQLite settings["timezone"] overrides OS tz
    prefs_os.update(timezone="America/Mexico_City", playwright_headless=True)
    eff3 = prefs_os.get_effective()
    assert eff3.timezone == "America/Mexico_City"
    assert eff3.timezone_source == "sqlite"
    assert eff3.playwright_headless is True

    # 4. Explicit AGENTPOST_TIMEZONE env var overrides SQLite
    monkeypatch.setenv("AGENTPOST_TIMEZONE", "Asia/Tokyo")
    settings_env = Settings(data_dir=tmp_path)
    prefs_env = PreferencesService(settings_env, sf, os_tz_detector=lambda: "Europe/Madrid")
    eff4 = prefs_env.get_effective()
    assert eff4.timezone == "Asia/Tokyo"
    assert eff4.timezone_source == "env"


def test_preferences_update_rejects_invalid_iana_timezone(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/prefs_bad.db")
    init_db(engine)
    sf = make_session_factory(engine)
    prefs = PreferencesService(Settings(data_dir=tmp_path), sf)

    with pytest.raises(ValidationError, match="timezone"):
        prefs.update(timezone="Mars/Olympus")


@pytest.mark.parametrize(
    "blocking_status",
    ["uploading", "scheduled", "scheduled_remote", "needs_review", "paused_quota"],
)
def test_delete_channel_blocks_active_needs_review_and_paused_quota(tmp_path, blocking_status):
    engine = create_db_engine(f"sqlite:///{tmp_path}/del_block.db")
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    svc.create_channel(
        slug="yt-busy",
        platform="youtube",
        adapter_mode="api",
        display_name="Busy",
        credentials_ref="busy.json",
    )
    pub = svc.schedule_publication(
        PublicationCreate(
            idempotency_key=f"blk-{blocking_status}",
            channel_slug="yt-busy",
            content_type="youtube_long",
            scheduled_at=datetime.now(UTC) + timedelta(days=1),
            timezone="UTC",
            title="Active",
            video_source="/synthetic/v.mp4",
        )
    )
    with sf() as db:
        row = db.get(Publication, pub.id)
        assert row is not None
        row.status = blocking_status
        db.commit()

    with pytest.raises(ConflictError, match=blocking_status):
        svc.delete_channel("yt-busy")


def test_delete_channel_cascades_published_and_respects_shared_credentials_ref(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/del_shared.db")
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)

    cred_dir = tmp_path / "credentials"
    prof_dir = tmp_path / "profiles"
    cred_dir.mkdir()
    prof_dir.mkdir()
    shared_cred = cred_dir / "shared_yt.json"
    shared_cred.write_text('{"token": "synthetic"}', encoding="utf-8")
    (prof_dir / "yt-one").mkdir()
    (prof_dir / "yt-one" / "cookies.db").write_bytes(b"1")
    (prof_dir / "yt-two").mkdir()

    svc.create_channel(
        slug="yt-one",
        platform="youtube",
        adapter_mode="api",
        display_name="One",
        credentials_ref="shared_yt.json",
    )
    svc.create_channel(
        slug="yt-two",
        platform="youtube",
        adapter_mode="api",
        display_name="Two",
        credentials_ref="shared_yt.json",
    )
    pub = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="hist-pub-1",
            channel_slug="yt-one",
            content_type="youtube_long",
            scheduled_at=datetime.now(UTC) - timedelta(days=1),
            timezone="UTC",
            title="Historical Published",
            video_source="/synthetic/v.mp4",
        )
    )
    with sf() as db:
        row = db.get(Publication, pub.id)
        assert row is not None
        row.status = "published"
        db.commit()

    # Delete yt-one: cascades published history, removes profiles/yt-one, keeps shared_yt.json
    svc.delete_channel("yt-one", credentials_dir=cred_dir, profiles_dir=prof_dir)
    assert not (prof_dir / "yt-one").exists()
    assert shared_cred.is_file()
    assert svc.list_publications() == []

    # Delete yt-two: now no other channel uses shared_yt.json -> unlinked cleanly
    svc.delete_channel("yt-two", credentials_dir=cred_dir, profiles_dir=prof_dir)
    assert not (prof_dir / "yt-two").exists()
    assert not shared_cred.exists()


def test_delete_channel_blocks_path_traversal_and_logs_warning_on_rmtree_error(
    tmp_path, monkeypatch, caplog
):
    engine = create_db_engine(f"sqlite:///{tmp_path}/del_sec.db")
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)

    cred_dir = tmp_path / "credentials"
    prof_dir = tmp_path / "profiles"
    cred_dir.mkdir()
    prof_dir.mkdir()
    outside = tmp_path / "do_not_delete.txt"
    outside.write_text("keep", encoding="utf-8")
    (prof_dir / "yt-tricky").mkdir()

    from agentpost.db.models import Channel

    with sf() as db:
        db.add(
            Channel(
                slug="yt-tricky",
                platform="youtube",
                adapter_mode="api",
                display_name="Tricky",
                credentials_ref="../do_not_delete.txt",
            )
        )
        db.commit()

    def _boom(_path):
        raise PermissionError("file locked")

    monkeypatch.setattr("shutil.rmtree", _boom)

    with caplog.at_level(logging.WARNING):
        svc.delete_channel("yt-tricky", credentials_dir=cred_dir, profiles_dir=prof_dir)

    assert outside.is_file()
    assert any("Failed to remove profile directory" in rec.message for rec in caplog.records)
