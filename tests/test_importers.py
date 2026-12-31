from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from agentpost.core.importers import ScheduleImporter, normalize_slug
from agentpost.core.publications import PublicationService
from agentpost.db.engine import create_db_engine, init_db, make_session_factory


@pytest.fixture()
def service(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/import.db")
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    svc.create_channel(
        slug="yt-demo",
        platform="youtube",
        adapter_mode="api",
        display_name="Demo YouTube",
        credentials_ref="yt.json",
    )
    svc.create_channel(
        slug="tt-demo",
        platform="tiktok",
        adapter_mode="api",
        display_name="Demo TikTok",
        credentials_ref="tt.json",
    )
    return svc


def test_normalize_slug_strips_accents_and_punctuation():
    assert normalize_slug("El Misterio del Cañón: ¿Realidad?") == "el-misterio-del-canon-realidad"


def test_import_json_dry_run_makes_no_db_writes(service, tmp_path):
    schedule_file = tmp_path / "schedule.json"
    schedule_file.write_text(
        json.dumps(
            [
                {
                    "idempotency_key": "json-1",
                    "channel_slug": "yt-demo",
                    "content_type": "youtube_long",
                    "scheduled_at": "2027-01-15T16:00:00-05:00",
                    "timezone": "America/Bogota",
                    "title": "Synthetic JSON Episode",
                    "description": "Full episode description",
                    "tags": ["history", "story"],
                    "video_source": "/synthetic/ep1.mp4",
                }
            ]
        ),
        encoding="utf-8",
    )
    importer = ScheduleImporter(service)
    report = importer.import_file(schedule_file, fmt="json", dry_run=True)
    assert report.errors == []
    assert report.created == 1
    assert service.list_publications() == []


def test_import_csv_creates_publications_with_utc_conversion(service, tmp_path):
    csv_file = tmp_path / "schedule.csv"
    csv_file.write_text(
        "idempotency_key,channel_slug,content_type,scheduled_at,timezone,title,description,"
        "tags,hashtags,video_source,thumbnail_source,subtitle_source,privacy,synthetic_content\n"
        "csv-1,yt-demo,youtube_long,2027-01-15T16:00:00-05:00,America/Bogota,CSV Ep,"
        "Desc,tag1;tag2,,/synthetic/ep.mp4,/synthetic/thumb.jpg,/synthetic/ep.srt,public,true\n",
        encoding="utf-8",
    )
    importer = ScheduleImporter(service)
    report = importer.import_file(csv_file, fmt="csv", dry_run=False)
    assert report.errors == []
    assert report.created == 1

    pubs = service.list_publications()
    assert len(pubs) == 1
    assert pubs[0].scheduled_at == datetime(2027, 1, 15, 21, 0, tzinfo=UTC)
    assert pubs[0].tags == ["tag1", "tag2"]
    assert pubs[0].synthetic_content is True
    assert len(pubs[0].subtitles) == 1


def test_import_rejects_invalid_timezone_in_csv(service, tmp_path):
    csv_file = tmp_path / "bad_tz.csv"
    csv_file.write_text(
        "idempotency_key,channel_slug,content_type,scheduled_at,timezone,title,description,"
        "tags,hashtags,video_source,thumbnail_source,subtitle_source,privacy,synthetic_content\n"
        "csv-bad,yt-demo,youtube_long,2027-01-15T16:00:00-05:00,Mars/Olympus,Bad TZ,"
        "Desc,,,/synthetic/ep.mp4,,,public,false\n",
        encoding="utf-8",
    )
    importer = ScheduleImporter(service)
    report = importer.import_file(csv_file, fmt="csv", dry_run=False)
    assert len(report.errors) == 1
    assert "timezone" in report.errors[0].lower()
    assert service.list_publications() == []


def test_import_metricool_markdown_parses_long_short_and_tiktok_entries(service, tmp_path):
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    (assets_dir / "el-misterio-del-canon.mp4").write_bytes(b"video")
    (assets_dir / "el-misterio-del-canon_short.mp4").write_bytes(b"short")
    (assets_dir / "el-misterio-del-canon.jpg").write_bytes(b"thumb")
    (assets_dir / "el-misterio-del-canon.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n")

    md_file = tmp_path / "calendar.md"
    md_file.write_text(
        """# Calendario Enero

## 2 ene · El Misterio del Cañón
**Estado:** Pendiente
**Título:** El Misterio del Cañón Antiguo
**Título short y TikTok:** ¿Qué pasó en el cañón? #Shorts
**Hashtags short y TikTok:** #historia #misterio #curiosidades
```
Primer párrafo de la historia fascinante.

Segundo párrafo con capítulos:
00:00 Introducción
01:00 Desarrollo
```

## 5 ene · Episodio Ya Publicado
**Estado:** Públicado
**Título:** Ya salió
**Título short y TikTok:** Ya salió short
**Hashtags short y TikTok:** #test
```
No debe importarse.
```

## 8 ene · Episodio Sin Video
**Estado:** Revisión Rara
**Título:** Sin Video Todavía
**Título short y TikTok:** Sin Video Short
**Hashtags short y TikTok:** #pendiente
```
Descripción de borrador.
```
""",
        encoding="utf-8",
    )

    importer = ScheduleImporter(service)
    report = importer.import_file(
        md_file,
        fmt="markdown",
        dry_run=False,
        year=2027,
        youtube_channel="yt-demo",
        tiktok_channel="tt-demo",
        assets_dir=assets_dir,
    )
    assert report.errors == []
    # 3 entries for 2 ene (scheduled) + 3 entries for 8 ene (draft); 5 ene skipped
    assert report.created == 6
    assert report.drafts == 3
    assert any("publicado" in w.lower() or "skipped" in w.lower() for w in report.warnings)
    assert any("unrecognized" in w.lower() for w in report.warnings)

    pubs = service.list_publications()
    assert len(pubs) == 6
    jan2 = [p for p in pubs if p.scheduled_at.day == 2]
    assert len(jan2) == 3
    by_type = {p.content_type: p for p in jan2}
    assert by_type["youtube_long"].scheduled_at == datetime(2027, 1, 2, 21, 0, tzinfo=UTC)
    assert by_type["youtube_long"].status == "scheduled"
    assert by_type["youtube_long"].thumbnail_source == str(assets_dir / "el-misterio-del-canon.jpg")
    assert len(by_type["youtube_long"].subtitles) == 1
    assert by_type["youtube_short"].scheduled_at == datetime(2027, 1, 2, 23, 0, tzinfo=UTC)
    assert by_type["tiktok"].scheduled_at == datetime(2027, 1, 2, 23, 0, tzinfo=UTC)

    # Re-importing the same Markdown is idempotent (updates, does not duplicate)
    report2 = importer.import_file(
        md_file,
        fmt="markdown",
        dry_run=False,
        year=2027,
        youtube_channel="yt-demo",
        tiktok_channel="tt-demo",
        assets_dir=assets_dir,
    )
    assert report2.created == 0
    assert report2.updated == 6
    assert len(service.list_publications()) == 6
