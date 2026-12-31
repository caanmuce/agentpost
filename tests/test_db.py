from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, StatementError

from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.db.models import Channel, Publication, QuotaLedger, Setting, UploadRun


def test_create_channel_and_publication_enforces_unique_idempotency_key(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/test.db")
    init_db(engine)
    Session = make_session_factory(engine)
    with Session() as db:
        ch = Channel(
            slug="yt-main",
            platform="youtube",
            adapter_mode="api",
            display_name="Main Channel",
            credentials_ref="yt.json",
            config={"default_category": "27"},
        )
        db.add(ch)
        db.flush()

        p1 = Publication(
            idempotency_key="2027-01-02:youtube_long:episode-01",
            channel_id=ch.id,
            content_type="youtube_long",
            status="scheduled",
            scheduled_at=datetime(2027, 1, 2, 21, 0, tzinfo=UTC),
            timezone="America/Bogota",
            title="Synthetic Episode 01",
            description="Description",
            video_source="/synthetic/ep01.mp4",
        )
        db.add(p1)
        db.commit()

        p2 = Publication(
            idempotency_key="2027-01-02:youtube_long:episode-01",
            channel_id=ch.id,
            content_type="youtube_long",
            status="scheduled",
            scheduled_at=datetime(2027, 1, 2, 21, 0, tzinfo=UTC),
            timezone="America/Bogota",
            title="Duplicate",
            description="Desc",
            video_source="/synthetic/ep01.mp4",
        )
        db.add(p2)
        with pytest.raises(IntegrityError):
            db.commit()


def test_utc_datetime_rejects_naive_and_normalizes_aware_to_utc(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/tz.db")
    init_db(engine)
    Session = make_session_factory(engine)
    with Session() as db:
        ch = Channel(
            slug="yt-tz",
            platform="youtube",
            adapter_mode="api",
            display_name="TZ Channel",
            credentials_ref="yt.json",
        )
        db.add(ch)
        db.commit()

        naive = Publication(
            idempotency_key="naive-test",
            channel_id=ch.id,
            content_type="youtube_long",
            status="scheduled",
            scheduled_at=datetime(2027, 1, 2, 16, 0),  # naive!
            timezone="America/Bogota",
            title="Naive",
            description="Desc",
            video_source="/synthetic/v.mp4",
        )
        db.add(naive)
        with pytest.raises(StatementError):
            db.commit()
        db.rollback()

        bogota_tz = timezone(timedelta(hours=-5))
        aware = Publication(
            idempotency_key="aware-test",
            channel_id=ch.id,
            content_type="youtube_long",
            status="scheduled",
            scheduled_at=datetime(2027, 1, 2, 16, 0, tzinfo=bogota_tz),
            timezone="America/Bogota",
            title="Aware",
            description="Desc",
            video_source="/synthetic/v.mp4",
            steps_completed=["video_uploaded"],
        )
        db.add(aware)
        db.commit()
        pub_id = aware.id

    with Session() as db:
        loaded = db.get(Publication, pub_id)
        assert loaded is not None
        assert loaded.scheduled_at.tzinfo == UTC
        assert loaded.scheduled_at == datetime(2027, 1, 2, 21, 0, tzinfo=UTC)
        assert loaded.steps_completed == ["video_uploaded"]


def test_sqlite_pragmas_wal_foreign_keys_and_busy_timeout(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/pragmas.db")
    with engine.connect() as conn:
        journal = conn.execute(text("PRAGMA journal_mode")).scalar_one()
        fk = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
        busy = conn.execute(text("PRAGMA busy_timeout")).scalar_one()
    assert str(journal).lower() == "wal"
    assert fk == 1
    assert busy >= 5000


def test_alembic_upgrade_head_on_clean_db(tmp_path):
    db_file = tmp_path / "alembic_clean.db"
    alembic_ini = Path(__file__).resolve().parent.parent / "alembic.ini"
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")
    command.upgrade(cfg, "head")

    engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {"channels", "publications", "upload_runs", "quota_ledger", "settings"} <= tables

    pub_cols = {c["name"] for c in inspector.get_columns("publications")}
    assert {"next_retry_at", "upload_started_at", "steps_completed", "remote_video_id"} <= pub_cols

    ch_cols = {c["name"] for c in inspector.get_columns("channels")}
    assert "config" in ch_cols

    # Smoke-check ORM models against migrated schema
    Session = make_session_factory(engine)
    with Session() as db:
        ch = Channel(
            slug="tt-main",
            platform="tiktok",
            adapter_mode="api",
            display_name="TikTok",
            credentials_ref="tt.json",
            config={"publish_mode": "inbox"},
        )
        db.add(ch)
        db.flush()
        db.add(QuotaLedger(channel_id=ch.id, day_utc="2027-01-02", units_used=1600))
        db.add(Setting(key="workspace_label", value="Studio"))
        pub = Publication(
            idempotency_key="tt-1",
            channel_id=ch.id,
            content_type="tiktok",
            status="scheduled",
            scheduled_at=datetime(2027, 1, 2, 23, 0, tzinfo=UTC),
            timezone="America/Bogota",
            title="Short",
            description="Caption",
            video_source="/synthetic/short.mp4",
        )
        db.add(pub)
        db.flush()
        db.add(
            UploadRun(
                publication_id=pub.id,
                adapter="tiktok_api",
                started_at=datetime(2027, 1, 2, 23, 0, tzinfo=UTC),
                outcome="dry_run",
                steps_completed=[],
                quota_cost=0,
            )
        )
        db.commit()


def test_utc_datetime_sqlite_lexicographical_format_and_sql_lte_comparison(tmp_path):
    import re

    from sqlalchemy import select

    engine = create_db_engine(f"sqlite:///{tmp_path}/lex.db")
    init_db(engine)
    Session = make_session_factory(engine)
    tz_bogota = timezone(timedelta(hours=-5))
    tz_madrid = timezone(timedelta(hours=2))

    with Session() as db:
        ch = Channel(
            slug="yt-lex",
            platform="youtube",
            adapter_mode="api",
            display_name="Lex",
            credentials_ref="yt.json",
        )
        db.add(ch)
        db.flush()
        # 20:30:00.123456 UTC (from +02:00)
        db.add(
            Publication(
                idempotency_key="lex-early",
                channel_id=ch.id,
                content_type="youtube_long",
                status="scheduled",
                scheduled_at=datetime(2027, 1, 2, 22, 30, 0, 123456, tzinfo=tz_madrid),
                timezone="Europe/Madrid",
                title="Early",
                description="Desc",
                video_source="/synthetic/1.mp4",
            )
        )
        # 21:00:00.000000 UTC (from -05:00)
        db.add(
            Publication(
                idempotency_key="lex-late",
                channel_id=ch.id,
                content_type="youtube_long",
                status="scheduled",
                scheduled_at=datetime(2027, 1, 2, 16, 0, 0, 0, tzinfo=tz_bogota),
                timezone="America/Bogota",
                title="Late",
                description="Desc",
                video_source="/synthetic/2.mp4",
            )
        )
        db.commit()

    with engine.connect() as conn:
        raw_rows = conn.execute(
            text("SELECT idempotency_key, scheduled_at FROM publications ORDER BY scheduled_at ASC")
        ).fetchall()
    assert [r[0] for r in raw_rows] == ["lex-early", "lex-late"]
    for _, raw_ts in raw_rows:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{6}", raw_ts), raw_ts

    # Real SQL <= comparison using non-UTC aware cutoff (20:45 UTC expressed in -05:00 = 15:45)
    cutoff_bogota = datetime(2027, 1, 2, 15, 45, 0, tzinfo=tz_bogota)
    with Session() as db:
        due = list(
            db.scalars(
                select(Publication)
                .where(Publication.scheduled_at <= cutoff_bogota)
                .order_by(Publication.scheduled_at.asc())
            ).all()
        )
    assert [p.idempotency_key for p in due] == ["lex-early"]
