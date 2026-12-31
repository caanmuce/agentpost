from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agentpost.core.errors import ConflictError, ValidationError
from agentpost.core.publications import PublicationCreate, PublicationService, PublicationUpdate
from agentpost.core.quota import QuotaTracker
from agentpost.core.validation import validate_publication_metadata
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.db.models import STEP_VIDEO_UPLOADED, Publication


@pytest.fixture()
def session_factory(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/pub.db")
    init_db(engine)
    return make_session_factory(engine)


def test_youtube_title_over_100_chars_and_tags_over_500_chars_fail_validation():
    payload = PublicationCreate(
        idempotency_key="yt-invalid-1",
        channel_slug="yt-main",
        content_type="youtube_long",
        scheduled_at=datetime(2027, 1, 10, 21, 0, tzinfo=UTC),
        timezone="America/Bogota",
        title="A" * 101,
        description="D" * 5001,
        tags=["tag" * 40 for _ in range(5)],
        video_source="/synthetic/ep.mp4",
    )
    errors = validate_publication_metadata(payload)
    assert any("100" in err for err in errors)
    assert any("5000" in err for err in errors)
    assert any("500" in err for err in errors)


def test_tiktok_caption_over_2200_chars_fails_validation():
    payload = PublicationCreate(
        idempotency_key="tt-invalid-1",
        channel_slug="tt-main",
        content_type="tiktok",
        scheduled_at=datetime(2027, 1, 10, 23, 0, tzinfo=UTC),
        timezone="America/Bogota",
        title="Short Title",
        description="X" * 2190,
        hashtags=["#hashtagone", "#hashtagtwo"],
        video_source="/synthetic/short.mp4",
    )
    errors = validate_publication_metadata(payload)
    assert any("2200" in err for err in errors)


def test_naive_datetime_rejected_by_schedule_publication(session_factory):
    svc = PublicationService(session_factory)
    svc.create_channel(
        slug="yt-main",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Main",
        credentials_ref="yt.json",
    )
    payload = PublicationCreate(
        idempotency_key="naive-pub",
        channel_slug="yt-main",
        content_type="youtube_long",
        scheduled_at=datetime(2027, 1, 10, 16, 0),  # naive!
        timezone="America/Bogota",
        title="Valid Title",
        description="Desc",
        video_source="/synthetic/ep.mp4",
    )
    with pytest.raises(ValidationError, match="timezone-aware"):
        svc.schedule_publication(payload)


def test_invalid_timezone_rejected_by_schedule_publication(session_factory):
    svc = PublicationService(session_factory)
    svc.create_channel(
        slug="yt-main",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Main",
        credentials_ref="yt.json",
    )
    payload = PublicationCreate(
        idempotency_key="bad-tz-pub",
        channel_slug="yt-main",
        content_type="youtube_long",
        scheduled_at=datetime(2027, 1, 10, 21, 0, tzinfo=UTC),
        timezone="Not/AZone",
        title="Valid Title",
        description="Desc",
        video_source="/synthetic/ep.mp4",
    )
    with pytest.raises(ValidationError, match="timezone"):
        svc.schedule_publication(payload)


def test_update_or_cancel_scheduled_remote_raises_conflict_error(session_factory):
    svc = PublicationService(session_factory)
    svc.create_channel(
        slug="yt-main",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Main",
        credentials_ref="yt.json",
    )
    pub = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="remote-1",
            channel_slug="yt-main",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 1, 10, 21, 0, tzinfo=UTC),
            timezone="America/Bogota",
            title="Initial Title",
            description="Desc",
            video_source="/synthetic/ep.mp4",
        )
    )
    with session_factory() as db:
        row = db.get(Publication, pub.id)
        assert row is not None
        row.status = "scheduled_remote"
        db.commit()

    with pytest.raises(ConflictError, match="Studio"):
        svc.update_publication(pub.id, PublicationUpdate(title="New Title"))

    with pytest.raises(ConflictError, match="Studio"):
        svc.cancel_publication(pub.id)


def test_retry_failed_publication_preserves_remote_video_id_and_steps(session_factory):
    svc = PublicationService(session_factory)
    svc.create_channel(
        slug="yt-main",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Main",
        credentials_ref="yt.json",
    )
    pub = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="retry-1",
            channel_slug="yt-main",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 1, 10, 21, 0, tzinfo=UTC),
            timezone="America/Bogota",
            title="Retry Me",
            description="Desc",
            video_source="/synthetic/ep.mp4",
        )
    )
    with session_factory() as db:
        row = db.get(Publication, pub.id)
        assert row is not None
        row.status = "failed"
        row.remote_video_id = "yt_vid_123"
        row.steps_completed = [STEP_VIDEO_UPLOADED]
        row.attempts = 3
        row.last_error = "Thumbnail failed"
        db.commit()

    retried = svc.retry_publication(pub.id)
    assert retried.status == "scheduled"
    assert retried.remote_video_id == "yt_vid_123"
    assert retried.steps_completed == [STEP_VIDEO_UPLOADED]
    assert retried.attempts == 0
    assert retried.next_retry_at is None
    assert retried.last_error is None


def test_schedule_publication_upserts_by_idempotency_key(session_factory):
    svc = PublicationService(session_factory)
    svc.create_channel(
        slug="yt-main",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Main",
        credentials_ref="yt.json",
    )
    first = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="upsert-1",
            channel_slug="yt-main",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 1, 10, 21, 0, tzinfo=UTC),
            timezone="America/Bogota",
            title="Title V1",
            description="Desc",
            video_source="/synthetic/ep.mp4",
        )
    )
    second = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="upsert-1",
            channel_slug="yt-main",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 1, 10, 21, 0, tzinfo=UTC),
            timezone="America/Bogota",
            title="Title V2",
            description="Updated Desc",
            video_source="/synthetic/ep.mp4",
        )
    )
    assert second.id == first.id
    assert second.title == "Title V2"


def test_quota_tracker_enforces_daily_limit(session_factory):
    svc = PublicationService(session_factory)
    ch = svc.create_channel(
        slug="yt-quota",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Quota",
        credentials_ref="yt.json",
        daily_quota_limit=3500,
    )
    tracker = QuotaTracker(session_factory)
    day = "2027-01-10"

    assert tracker.get_used(ch.id, day) == 0
    assert tracker.can_afford(ch, 2050, day_utc=day) is True

    total = tracker.record(ch.id, 2050, day_utc=day)
    assert total == 2050
    assert tracker.can_afford(ch, 1600, day_utc=day) is False
    assert tracker.can_afford(ch, 1450, day_utc=day) is True
