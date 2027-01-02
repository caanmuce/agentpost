from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload, sessionmaker

from agentpost.adapters.base import PlatformAdapter
from agentpost.adapters.registry import AdapterRegistry
from agentpost.core.errors import (
    AmbiguousUploadError,
    PermanentPlatformError,
    QuotaExceededError,
)
from agentpost.core.quota import QuotaTracker, next_utc_midnight, utc_day_key
from agentpost.db.models import Publication, UploadRun, utc_now
from agentpost.sources.registry import AssetResolver

logger = logging.getLogger(__name__)
BASE_BACKOFF_SECONDS = 60


@dataclass
class RunSummary:
    processed: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped_quota: int = 0
    promoted_published: int = 0
    recovered_stale_uploading: int = 0


def _is_dispatch_eligible(pub: Publication, adapter: PlatformAdapter, now: datetime) -> bool:
    scheduled_utc = pub.scheduled_at.astimezone(UTC)
    if not adapter.supports_native_schedule or adapter.max_schedule_ahead_days == 0:
        return scheduled_utc <= now
    if adapter.max_schedule_ahead_days is None:
        return True
    horizon = now + timedelta(days=adapter.max_schedule_ahead_days)
    return scheduled_utc <= horizon


class WorkerRunner:
    """Polls dispatch-eligible publications and executes idempotent uploads."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        adapter_registry: AdapterRegistry,
        asset_resolver: AssetResolver,
        quota_tracker: QuotaTracker,
        *,
        stale_upload_timeout_seconds: int = 3600,
    ) -> None:
        self._session_factory = session_factory
        self._adapters = adapter_registry
        self._resolver = asset_resolver
        self._quota = quota_tracker
        self._stale_upload_timeout_seconds = stale_upload_timeout_seconds
        self._run_lock = threading.Lock()

    def _recover_stale_uploads(self, now: datetime, *, dry_run: bool) -> int:
        """Move publications stuck in 'uploading' past the threshold to 'needs_review'."""
        cutoff = now - timedelta(seconds=self._stale_upload_timeout_seconds)
        with self._session_factory() as db:
            stale_rows = list(
                db.scalars(
                    select(Publication).where(
                        Publication.status == "uploading",
                        (Publication.upload_started_at <= cutoff)
                        | (Publication.upload_started_at.is_(None)),
                    )
                ).all()
            )
            if not dry_run and stale_rows:
                for row in stale_rows:
                    row.status = "needs_review"
                    row.last_error = (
                        f"Upload remained in 'uploading' past "
                        f"{self._stale_upload_timeout_seconds}s threshold; moved to "
                        "needs_review to prevent duplicate upload."
                    )
                    row.updated_at = now
                db.commit()
            return len(stale_rows)

    def _promote_past_remote(self, now: datetime, *, dry_run: bool) -> int:
        with self._session_factory() as db:
            rows = list(
                db.scalars(
                    select(Publication).where(
                        Publication.status == "scheduled_remote",
                        Publication.scheduled_at <= now,
                    )
                ).all()
            )
            if not dry_run and rows:
                for row in rows:
                    row.status = "published"
                    row.updated_at = now
                db.commit()
            return len(rows)

    def _claim_publication(self, pub_id: str, now: datetime) -> bool:
        """Atomically transition a due publication to 'uploading' to prevent double-processing."""
        with self._session_factory() as db:
            result = db.execute(
                update(Publication)
                .where(
                    Publication.id == pub_id,
                    Publication.status.in_(["scheduled", "paused_quota"]),
                    (Publication.next_retry_at.is_(None)) | (Publication.next_retry_at <= now),
                )
                .values(status="uploading", upload_started_at=now, updated_at=now)
            )
            db.commit()
            return (result.rowcount or 0) == 1

    def _load_publication(self, pub_id: str) -> Publication | None:
        with self._session_factory() as db:
            return db.scalar(
                select(Publication)
                .options(joinedload(Publication.channel))
                .where(Publication.id == pub_id)
            )

    def _release_claim(self, pub_id: str, restore_status: str) -> None:
        with self._session_factory() as db:
            row = db.get(Publication, pub_id)
            if row is not None and row.status == "uploading":
                row.status = restore_status
                row.upload_started_at = None
                row.updated_at = utc_now()
                db.commit()

    def _persist_step(
        self,
        pub_id: str,
        step: str,
        remote_video_id: str | None,
        remote_url: str | None,
    ) -> None:
        """Commit remote_video_id and completed step immediately for crash-safe idempotency."""
        with self._session_factory() as db:
            pub = db.get(Publication, pub_id)
            if pub is None:
                return
            if remote_video_id:
                pub.remote_video_id = remote_video_id
            if remote_url:
                pub.remote_url = remote_url
            steps = list(pub.steps_completed or [])
            if step not in steps:
                steps.append(step)
            pub.steps_completed = steps
            pub.updated_at = utc_now()
            db.commit()

    def run_once(
        self,
        *,
        dry_run: bool = False,
        limit: int | None = None,
        now: datetime | None = None,
    ) -> RunSummary:
        with self._run_lock:
            return self._run_once_locked(dry_run=dry_run, limit=limit, now=now)

    def _run_once_locked(
        self,
        *,
        dry_run: bool = False,
        limit: int | None = None,
        now: datetime | None = None,
    ) -> RunSummary:
        current = (now or utc_now()).astimezone(UTC)
        day_key = utc_day_key(current)
        summary = RunSummary()
        summary.recovered_stale_uploading = self._recover_stale_uploads(current, dry_run=dry_run)
        summary.promoted_published = self._promote_past_remote(current, dry_run=dry_run)

        with self._session_factory() as db:
            candidates = list(
                db.scalars(
                    select(Publication)
                    .options(joinedload(Publication.channel))
                    .where(Publication.status.in_(["scheduled", "paused_quota"]))
                    .order_by(Publication.scheduled_at.asc())
                )
                .unique()
                .all()
            )

        exhausted_channels: set[str] = set()

        for candidate in candidates:
            if limit is not None and summary.processed >= limit:
                break
            if (
                candidate.next_retry_at is not None
                and candidate.next_retry_at.astimezone(UTC) > current
            ):
                continue

            channel = candidate.channel
            if channel.id in exhausted_channels:
                summary.skipped_quota += 1
                continue

            adapter = self._adapters.get(channel.platform, channel.adapter_mode)
            if not _is_dispatch_eligible(candidate, adapter, current):
                continue

            est_cost = adapter.estimate_quota_cost(candidate)
            if not self._quota.can_afford(channel, est_cost, day_utc=day_key):
                exhausted_channels.add(channel.id)
                summary.skipped_quota += 1
                continue

            prior_status = candidate.status
            pub = candidate
            if not dry_run:
                if not self._claim_publication(candidate.id, current):
                    continue
                fresh = self._load_publication(candidate.id)
                if fresh is None:
                    continue
                pub = fresh
                channel = pub.channel
                adapter = self._adapters.get(channel.platform, channel.adapter_mode)
                if not _is_dispatch_eligible(pub, adapter, current):
                    self._release_claim(pub.id, prior_status)
                    continue
                fresh_cost = adapter.estimate_quota_cost(pub)
                if not self._quota.can_afford(channel, fresh_cost, day_utc=day_key):
                    self._release_claim(pub.id, prior_status)
                    exhausted_channels.add(channel.id)
                    summary.skipped_quota += 1
                    continue

            summary.processed += 1
            started_at = current

            def _on_step(
                step: str,
                vid: str | None,
                url: str | None,
                _pub_id: str = pub.id,
            ) -> None:
                if not dry_run:
                    self._persist_step(_pub_id, step, vid, url)

            try:
                with self._resolver.resolve_for_publication(pub) as assets:
                    result = adapter.publish(
                        pub,
                        assets,
                        dry_run=dry_run,
                        on_step_complete=_on_step,
                    )

                if dry_run:
                    with self._session_factory() as db:
                        db.add(
                            UploadRun(
                                publication_id=pub.id,
                                adapter=adapter.name,
                                started_at=started_at,
                                finished_at=utc_now(),
                                outcome="dry_run",
                                steps_completed=list(result.steps_completed),
                                quota_cost=result.quota_cost,
                            )
                        )
                        db.commit()
                    summary.succeeded += 1
                    continue

                if result.quota_cost > 0:
                    self._quota.record(channel.id, result.quota_cost, day_utc=day_key)

                with self._session_factory() as db:
                    row = db.get(Publication, pub.id)
                    if row is not None:
                        row.status = result.status
                        row.remote_video_id = result.remote_video_id
                        row.remote_url = result.remote_url
                        row.steps_completed = list(result.steps_completed)
                        row.next_retry_at = None
                        row.last_error = None
                        row.updated_at = utc_now()
                    db.add(
                        UploadRun(
                            publication_id=pub.id,
                            adapter=adapter.name,
                            started_at=started_at,
                            finished_at=utc_now(),
                            outcome="success",
                            steps_completed=list(result.steps_completed),
                            quota_cost=result.quota_cost,
                        )
                    )
                    db.commit()
                summary.succeeded += 1

            except AmbiguousUploadError as exc:
                summary.failed += 1
                if dry_run:
                    logger.warning("Dry-run ambiguous error for %s: %s", pub.id, exc)
                    continue
                self._record_failure(
                    pub.id,
                    adapter.name,
                    started_at,
                    str(exc),
                    new_status="needs_review",
                    increment_attempts=False,
                    next_retry_at=None,
                )

            except PermanentPlatformError as exc:
                summary.failed += 1
                if dry_run:
                    logger.warning("Dry-run permanent error for %s: %s", pub.id, exc)
                    continue
                self._record_failure(
                    pub.id,
                    adapter.name,
                    started_at,
                    str(exc),
                    new_status="failed",
                    increment_attempts=True,
                    next_retry_at=None,
                )

            except QuotaExceededError as exc:
                exhausted_channels.add(channel.id)
                summary.skipped_quota += 1
                if dry_run:
                    logger.warning("Dry-run quota error for %s: %s", pub.id, exc)
                    continue
                self._record_failure(
                    pub.id,
                    adapter.name,
                    started_at,
                    str(exc),
                    new_status="paused_quota",
                    increment_attempts=False,
                    next_retry_at=next_utc_midnight(current),
                )

            except Exception as exc:
                summary.failed += 1
                if dry_run:
                    logger.warning("Dry-run transient error for %s: %s", pub.id, exc)
                    continue
                with self._session_factory() as db:
                    row = db.get(Publication, pub.id)
                    next_attempts = (row.attempts + 1) if row is not None else 1
                    max_att = row.max_attempts if row is not None else 3

                if next_attempts < max_att:
                    backoff = BASE_BACKOFF_SECONDS * (2 ** (next_attempts - 1))
                    self._record_failure(
                        pub.id,
                        adapter.name,
                        started_at,
                        str(exc),
                        new_status="scheduled",
                        increment_attempts=True,
                        next_retry_at=current + timedelta(seconds=backoff),
                    )
                else:
                    self._record_failure(
                        pub.id,
                        adapter.name,
                        started_at,
                        str(exc),
                        new_status="failed",
                        increment_attempts=True,
                        next_retry_at=None,
                    )

        return summary

    def _record_failure(
        self,
        pub_id: str,
        adapter_name: str,
        started_at: datetime,
        error_message: str,
        *,
        new_status: str,
        increment_attempts: bool,
        next_retry_at: datetime | None,
    ) -> None:
        with self._session_factory() as db:
            row = db.get(Publication, pub_id)
            steps = list(row.steps_completed or []) if row is not None else []
            if row is not None:
                row.status = new_status
                if increment_attempts:
                    row.attempts += 1
                row.next_retry_at = next_retry_at
                row.last_error = error_message
                row.updated_at = utc_now()
            db.add(
                UploadRun(
                    publication_id=pub_id,
                    adapter=adapter_name,
                    started_at=started_at,
                    finished_at=utc_now(),
                    outcome="failed",
                    steps_completed=steps,
                    error_message=error_message,
                    quota_cost=0,
                )
            )
            db.commit()
