from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentpost.adapters.base import PublishResult
from agentpost.adapters.registry import AdapterRegistry
from agentpost.core.errors import (
    AmbiguousUploadError,
    PermanentPlatformError,
    QuotaExceededError,
)
from agentpost.core.publications import PublicationCreate, PublicationService
from agentpost.core.quota import QuotaTracker
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.db.models import STEP_THUMBNAIL_SET, STEP_VIDEO_UPLOADED, Publication
from agentpost.sources.local import LocalFileSource
from agentpost.sources.registry import AssetResolver
from agentpost.worker.runner import WorkerRunner


class _StubAdapter:
    def __init__(
        self,
        *,
        name: str,
        supports_native_schedule: bool = True,
        max_schedule_ahead_days: int | None = None,
        cost: int = 1600,
        behavior=None,
    ):
        self.name = name
        self.supports_native_schedule = supports_native_schedule
        self.max_schedule_ahead_days = max_schedule_ahead_days
        self._cost = cost
        self._behavior = behavior
        self.calls: list[str] = []

    def validate_publication(self, pub):
        return []

    def estimate_quota_cost(self, pub):
        return self._cost

    def publish(self, pub, assets, *, dry_run=False, on_step_complete=None):
        self.calls.append(pub.idempotency_key)
        if self._behavior is not None:
            return self._behavior(pub, assets, dry_run=dry_run, on_step_complete=on_step_complete)
        if on_step_complete:
            on_step_complete(STEP_VIDEO_UPLOADED, f"vid_{pub.idempotency_key}", "https://youtu.be/x")
        return PublishResult(
            status="scheduled_remote" if self.supports_native_schedule else "published",
            remote_video_id=f"vid_{pub.idempotency_key}",
            remote_url="https://youtu.be/x",
            steps_completed=[STEP_VIDEO_UPLOADED],
            quota_cost=self._cost,
        )


@pytest.fixture()
def env(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/worker.db")
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    quota = QuotaTracker(sf)
    video = tmp_path / "ep.mp4"
    video.write_bytes(b"mp4")
    resolver = AssetResolver([LocalFileSource()])
    return sf, svc, quota, resolver, video


def test_run_once_promotes_past_scheduled_remote_to_published(env):
    sf, svc, quota, resolver, video = env
    svc.create_channel(
        slug="yt-1", platform="youtube", adapter_mode="api", display_name="YT", credentials_ref="a"
    )
    now = datetime(2027, 1, 10, 22, 0, tzinfo=UTC)
    pub = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="past-remote",
            channel_slug="yt-1",
            content_type="youtube_long",
            scheduled_at=now - timedelta(hours=1),
            timezone="America/Bogota",
            title="Past",
            video_source=str(video),
        )
    )
    with sf() as db:
        row = db.get(Publication, pub.id)
        assert row is not None
        row.status = "scheduled_remote"
        db.commit()

    reg = AdapterRegistry()
    reg.register("youtube", "api", _StubAdapter(name="youtube_api"))
    runner = WorkerRunner(sf, reg, resolver, quota)
    summary = runner.run_once(now=now)
    assert summary.promoted_published == 1
    assert svc.get_publication(pub.id).status == "published"


def test_run_once_respects_adapter_lead_window_for_tiktok_api_vs_youtube_api(env):
    sf, svc, quota, resolver, video = env
    svc.create_channel(
        slug="yt-1", platform="youtube", adapter_mode="api", display_name="YT", credentials_ref="a"
    )
    svc.create_channel(
        slug="tt-1", platform="tiktok", adapter_mode="api", display_name="TT", credentials_ref="b"
    )
    now = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
    future = now + timedelta(days=5)

    svc.schedule_publication(
        PublicationCreate(
            idempotency_key="yt-future",
            channel_slug="yt-1",
            content_type="youtube_long",
            scheduled_at=future,
            timezone="America/Bogota",
            title="YT Future",
            video_source=str(video),
        )
    )
    svc.schedule_publication(
        PublicationCreate(
            idempotency_key="tt-future",
            channel_slug="tt-1",
            content_type="tiktok",
            scheduled_at=future,
            timezone="America/Bogota",
            title="TT Future",
            video_source=str(video),
        )
    )

    yt_adapter = _StubAdapter(
        name="youtube_api", supports_native_schedule=True, max_schedule_ahead_days=None
    )
    tt_adapter = _StubAdapter(
        name="tiktok_api", supports_native_schedule=False, max_schedule_ahead_days=0, cost=0
    )
    reg = AdapterRegistry()
    reg.register("youtube", "api", yt_adapter)
    reg.register("tiktok", "api", tt_adapter)

    runner = WorkerRunner(sf, reg, resolver, quota)
    summary = runner.run_once(now=now)
    assert summary.succeeded == 1
    assert yt_adapter.calls == ["yt-future"]
    assert tt_adapter.calls == []


def test_run_once_stops_channel_when_daily_quota_reached_and_continues_other_channels(env):
    sf, svc, quota, resolver, video = env
    svc.create_channel(
        slug="yt-limited",
        platform="youtube",
        adapter_mode="api",
        display_name="YT Limited",
        credentials_ref="a",
        daily_quota_limit=2000,
    )
    svc.create_channel(
        slug="tt-free",
        platform="tiktok",
        adapter_mode="api",
        display_name="TT Free",
        credentials_ref="b",
    )
    now = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
    for i in range(2):
        svc.schedule_publication(
            PublicationCreate(
                idempotency_key=f"yt-{i}",
                channel_slug="yt-limited",
                content_type="youtube_long",
                scheduled_at=now + timedelta(hours=i + 1),
                timezone="America/Bogota",
                title=f"YT {i}",
                video_source=str(video),
            )
        )
    svc.schedule_publication(
        PublicationCreate(
            idempotency_key="tt-due",
            channel_slug="tt-free",
            content_type="tiktok",
            scheduled_at=now - timedelta(minutes=5),
            timezone="America/Bogota",
            title="TT Due",
            video_source=str(video),
        )
    )

    yt_adapter = _StubAdapter(name="youtube_api", cost=1600)
    tt_adapter = _StubAdapter(
        name="tiktok_api", supports_native_schedule=False, max_schedule_ahead_days=0, cost=0
    )
    reg = AdapterRegistry()
    reg.register("youtube", "api", yt_adapter)
    reg.register("tiktok", "api", tt_adapter)

    runner = WorkerRunner(sf, reg, resolver, quota)
    summary = runner.run_once(now=now)
    assert summary.succeeded == 2
    assert summary.skipped_quota == 1
    assert yt_adapter.calls == ["yt-0"]
    assert tt_adapter.calls == ["tt-due"]


def test_partial_failure_persists_remote_video_id_and_retry_succeeds_without_duplicate(env):
    sf, svc, quota, resolver, video = env
    svc.create_channel(
        slug="yt-1", platform="youtube", adapter_mode="api", display_name="YT", credentials_ref="a"
    )
    now = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
    pub = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="partial-1",
            channel_slug="yt-1",
            content_type="youtube_long",
            scheduled_at=now + timedelta(days=1),
            timezone="America/Bogota",
            title="Partial",
            video_source=str(video),
        )
    )

    video_uploads = 0

    def flaky_behavior(p, assets, *, dry_run=False, on_step_complete=None):
        nonlocal video_uploads
        if not p.remote_video_id:
            video_uploads += 1
            if on_step_complete:
                on_step_complete(STEP_VIDEO_UPLOADED, "VID_PERSISTED", "https://youtu.be/VID_PERSISTED")
            raise RuntimeError("Transient thumbnail error")
        return PublishResult(
            status="scheduled_remote",
            remote_video_id=p.remote_video_id,
            remote_url=p.remote_url or "https://youtu.be/VID_PERSISTED",
            steps_completed=[STEP_VIDEO_UPLOADED, STEP_THUMBNAIL_SET],
            quota_cost=50,
        )

    reg = AdapterRegistry()
    reg.register("youtube", "api", _StubAdapter(name="youtube_api", behavior=flaky_behavior))
    runner = WorkerRunner(sf, reg, resolver, quota)

    s1 = runner.run_once(now=now)
    assert s1.failed == 1
    mid = svc.get_publication(pub.id)
    assert mid.remote_video_id == "VID_PERSISTED"
    assert mid.steps_completed == [STEP_VIDEO_UPLOADED]
    assert mid.status == "scheduled"  # attempts=1 < max_attempts=3, waiting for next_retry_at
    assert mid.next_retry_at is not None

    # Before next_retry_at, not picked up again
    s_early = runner.run_once(now=now + timedelta(seconds=5))
    assert s_early.processed == 0

    # After next_retry_at, resumes without re-uploading video
    s2 = runner.run_once(now=mid.next_retry_at + timedelta(seconds=1))
    assert s2.succeeded == 1
    assert video_uploads == 1
    done = svc.get_publication(pub.id)
    assert done.status == "scheduled_remote"
    assert STEP_THUMBNAIL_SET in done.steps_completed


def test_ambiguous_permanent_and_quota_exceeded_error_handling(env):
    sf, svc, quota, resolver, video = env
    svc.create_channel(
        slug="yt-1", platform="youtube", adapter_mode="api", display_name="YT", credentials_ref="a"
    )
    now = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)

    p_amb = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="amb-1",
            channel_slug="yt-1",
            content_type="youtube_long",
            scheduled_at=now + timedelta(hours=1),
            timezone="America/Bogota",
            title="Ambiguous",
            video_source=str(video),
        )
    )
    p_perm = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="perm-1",
            channel_slug="yt-1",
            content_type="youtube_long",
            scheduled_at=now + timedelta(hours=2),
            timezone="America/Bogota",
            title="Permanent",
            video_source=str(video),
        )
    )
    p_quota = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="quota-1",
            channel_slug="yt-1",
            content_type="youtube_long",
            scheduled_at=now + timedelta(hours=3),
            timezone="America/Bogota",
            title="Quota",
            video_source=str(video),
        )
    )

    def error_router(p, assets, *, dry_run=False, on_step_complete=None):
        if p.idempotency_key == "amb-1":
            raise AmbiguousUploadError("POST timeout")
        if p.idempotency_key == "perm-1":
            raise PermanentPlatformError("HTTP 400 invalid")
        raise QuotaExceededError("403 quotaExceeded")

    reg = AdapterRegistry()
    reg.register("youtube", "api", _StubAdapter(name="youtube_api", behavior=error_router, cost=0))
    runner = WorkerRunner(sf, reg, resolver, quota)
    runner.run_once(now=now)

    assert svc.get_publication(p_amb.id).status == "needs_review"
    assert svc.get_publication(p_perm.id).status == "failed"
    q_row = svc.get_publication(p_quota.id)
    assert q_row.status == "paused_quota"
    assert q_row.attempts == 0
    assert q_row.next_retry_at == datetime(2027, 1, 11, 0, 0, tzinfo=UTC)


def test_run_once_recovers_stale_uploading_to_needs_review_and_preserves_fresh(env):
    sf, svc, quota, resolver, video = env
    svc.create_channel(
        slug="yt-1", platform="youtube", adapter_mode="api", display_name="YT", credentials_ref="a"
    )
    now = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
    stale = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="stale-up",
            channel_slug="yt-1",
            content_type="youtube_long",
            scheduled_at=now + timedelta(hours=1),
            timezone="America/Bogota",
            title="Stale Upload",
            video_source=str(video),
        )
    )
    fresh = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="fresh-up",
            channel_slug="yt-1",
            content_type="youtube_long",
            scheduled_at=now + timedelta(hours=2),
            timezone="America/Bogota",
            title="Fresh Upload",
            video_source=str(video),
        )
    )
    with sf() as db:
        r_stale = db.get(Publication, stale.id)
        r_fresh = db.get(Publication, fresh.id)
        assert r_stale is not None and r_fresh is not None
        r_stale.status = "uploading"
        r_stale.upload_started_at = now - timedelta(seconds=1801)
        r_fresh.status = "uploading"
        r_fresh.upload_started_at = now - timedelta(seconds=60)
        db.commit()

    reg = AdapterRegistry()
    reg.register("youtube", "api", _StubAdapter(name="youtube_api"))
    runner = WorkerRunner(sf, reg, resolver, quota, stale_upload_timeout_seconds=1800)
    summary = runner.run_once(now=now)

    assert summary.recovered_stale_uploading == 1
    assert svc.get_publication(stale.id).status == "needs_review"
    assert svc.get_publication(fresh.id).status == "uploading"
