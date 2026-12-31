from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, sessionmaker

from agentpost.core.errors import ConflictError, NotFoundError, ValidationError
from agentpost.core.validation import (
    ensure_aware_utc,
    validate_iana_timezone,
    validate_publication_metadata,
)
from agentpost.db.models import Channel, Publication, utc_now

PlatformName = Literal["youtube", "tiktok"]
AdapterMode = Literal["api", "playwright"]
ContentType = Literal["youtube_long", "youtube_short", "tiktok"]
PrivacyLevel = Literal["public", "unlisted", "private"]

IMMUTABLE_STATUSES = frozenset({"uploading", "scheduled_remote", "published"})
MUTABLE_STATUSES = frozenset(
    {"draft", "scheduled", "queued", "failed", "paused_quota", "needs_review"}
)
RETRYABLE_STATUSES = frozenset({"failed", "needs_review", "paused_quota"})


class PublicationCreate(BaseModel):
    idempotency_key: str
    channel_slug: str
    content_type: ContentType
    scheduled_at: datetime
    timezone: str = "America/Bogota"
    title: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)
    category_id: str | None = None
    language: str = "es"
    privacy: PrivacyLevel = "public"
    synthetic_content: bool = False
    made_for_kids: bool = False
    playlist_id: str | None = None
    video_source: str = ""
    thumbnail_source: str | None = None
    subtitles: list[dict[str, Any]] = Field(default_factory=list)
    status: Literal["draft", "scheduled"] = "scheduled"
    max_attempts: int = 3


class PublicationUpdate(BaseModel):
    scheduled_at: datetime | None = None
    timezone: str | None = None
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    hashtags: list[str] | None = None
    category_id: str | None = None
    language: str | None = None
    privacy: PrivacyLevel | None = None
    synthetic_content: bool | None = None
    made_for_kids: bool | None = None
    playlist_id: str | None = None
    video_source: str | None = None
    thumbnail_source: str | None = None
    subtitles: list[dict[str, Any]] | None = None
    status: Literal["draft", "scheduled"] | None = None


class PublicationService:
    """Domain service for managing channels and publications."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_channel(
        self,
        *,
        slug: str,
        platform: PlatformName,
        adapter_mode: AdapterMode,
        display_name: str,
        credentials_ref: str = "",
        daily_quota_limit: int | None = None,
        config: dict[str, Any] | None = None,
    ) -> Channel:
        if daily_quota_limit is None and platform == "youtube" and adapter_mode == "api":
            daily_quota_limit = 10000
        channel_config = dict(config or {})
        if platform == "tiktok" and adapter_mode == "api":
            channel_config.setdefault("publish_mode", "inbox")

        with self._session_factory() as db:
            existing = db.scalar(select(Channel).where(Channel.slug == slug))
            if existing is not None:
                raise ConflictError(f"Channel with slug {slug!r} already exists")
            ch = Channel(
                slug=slug,
                platform=platform,
                adapter_mode=adapter_mode,
                display_name=display_name,
                credentials_ref=credentials_ref,
                config=channel_config,
                daily_quota_limit=daily_quota_limit,
            )
            db.add(ch)
            db.commit()
            db.refresh(ch)
            return ch

    def list_channels(self) -> list[Channel]:
        with self._session_factory() as db:
            return list(db.scalars(select(Channel).order_by(Channel.slug.asc())).all())

    def get_channel_by_slug(self, slug: str) -> Channel:
        with self._session_factory() as db:
            ch = db.scalar(select(Channel).where(Channel.slug == slug))
            if ch is None:
                raise NotFoundError(f"Channel {slug!r} not found")
            return ch

    def schedule_publication(self, data: PublicationCreate) -> Publication:
        errors = validate_publication_metadata(data)
        if errors:
            raise ValidationError("; ".join(errors), details=errors)
        scheduled_utc = ensure_aware_utc(data.scheduled_at)
        validate_iana_timezone(data.timezone)

        with self._session_factory() as db:
            channel = db.scalar(select(Channel).where(Channel.slug == data.channel_slug))
            if channel is None:
                raise NotFoundError(f"Channel {data.channel_slug!r} not found")

            self._assert_content_matches_platform(data.content_type, channel.platform)

            existing = db.scalar(
                select(Publication).where(Publication.idempotency_key == data.idempotency_key)
            )
            if existing is not None:
                if existing.status in IMMUTABLE_STATUSES:
                    raise ConflictError(
                        f"Publication {existing.id} is in status {existing.status!r} and cannot "
                        "be modified; edit directly in YouTube/TikTok Studio."
                    )
                existing.channel_id = channel.id
                existing.content_type = data.content_type
                existing.status = data.status
                existing.scheduled_at = scheduled_utc
                existing.timezone = data.timezone
                existing.title = data.title
                existing.description = data.description
                existing.tags = list(data.tags)
                existing.hashtags = list(data.hashtags)
                existing.category_id = data.category_id
                existing.language = data.language
                existing.privacy = data.privacy
                existing.synthetic_content = data.synthetic_content
                existing.made_for_kids = data.made_for_kids
                existing.playlist_id = data.playlist_id
                existing.video_source = data.video_source
                existing.thumbnail_source = data.thumbnail_source
                existing.subtitles = list(data.subtitles)
                existing.max_attempts = data.max_attempts
                existing.updated_at = utc_now()
                db.commit()
                db.refresh(existing)
                return existing

            pub = Publication(
                idempotency_key=data.idempotency_key,
                channel_id=channel.id,
                content_type=data.content_type,
                status=data.status,
                scheduled_at=scheduled_utc,
                timezone=data.timezone,
                title=data.title,
                description=data.description,
                tags=list(data.tags),
                hashtags=list(data.hashtags),
                category_id=data.category_id,
                language=data.language,
                privacy=data.privacy,
                synthetic_content=data.synthetic_content,
                made_for_kids=data.made_for_kids,
                playlist_id=data.playlist_id,
                video_source=data.video_source,
                thumbnail_source=data.thumbnail_source,
                subtitles=list(data.subtitles),
                max_attempts=data.max_attempts,
            )
            db.add(pub)
            db.commit()
            db.refresh(pub)
            return pub

    def list_publications(
        self,
        *,
        status: str | None = None,
        channel_slug: str | None = None,
        from_date: datetime | None = None,
        to_date: datetime | None = None,
    ) -> list[Publication]:
        with self._session_factory() as db:
            stmt = (
                select(Publication)
                .options(joinedload(Publication.channel))
                .order_by(Publication.scheduled_at.asc())
            )
            if status is not None:
                stmt = stmt.where(Publication.status == status)
            if channel_slug is not None:
                stmt = stmt.join(Channel).where(Channel.slug == channel_slug)
            if from_date is not None:
                stmt = stmt.where(Publication.scheduled_at >= ensure_aware_utc(from_date))
            if to_date is not None:
                stmt = stmt.where(Publication.scheduled_at <= ensure_aware_utc(to_date))
            return list(db.scalars(stmt).unique().all())

    def get_publication(self, pub_id: str) -> Publication:
        with self._session_factory() as db:
            stmt = (
                select(Publication)
                .options(joinedload(Publication.channel), joinedload(Publication.upload_runs))
                .where(Publication.id == pub_id)
            )
            pub = db.scalars(stmt).unique().one_or_none()
            if pub is None:
                raise NotFoundError(f"Publication {pub_id!r} not found")
            return pub

    def update_publication(self, pub_id: str, patch: PublicationUpdate) -> Publication:
        with self._session_factory() as db:
            pub = db.get(Publication, pub_id)
            if pub is None:
                raise NotFoundError(f"Publication {pub_id!r} not found")
            if pub.status in IMMUTABLE_STATUSES:
                raise ConflictError(
                    f"Cannot update publication in status {pub.status!r}; "
                    "please edit it directly in YouTube/TikTok Studio."
                )

            updates = patch.model_dump(exclude_unset=True)
            if "scheduled_at" in updates and updates["scheduled_at"] is not None:
                updates["scheduled_at"] = ensure_aware_utc(updates["scheduled_at"])
            if "timezone" in updates and updates["timezone"] is not None:
                validate_iana_timezone(updates["timezone"])

            for field, value in updates.items():
                setattr(pub, field, value)

            errors = validate_publication_metadata(pub)
            if errors:
                db.rollback()
                raise ValidationError("; ".join(errors), details=errors)

            pub.updated_at = utc_now()
            db.commit()
            db.refresh(pub)
            return pub

    def cancel_publication(self, pub_id: str) -> Publication:
        with self._session_factory() as db:
            pub = db.get(Publication, pub_id)
            if pub is None:
                raise NotFoundError(f"Publication {pub_id!r} not found")
            if pub.status in IMMUTABLE_STATUSES:
                raise ConflictError(
                    f"Cannot cancel publication in status {pub.status!r}; "
                    "please cancel or delete it directly in YouTube/TikTok Studio."
                )
            pub.status = "canceled"
            pub.next_retry_at = None
            pub.updated_at = utc_now()
            db.commit()
            db.refresh(pub)
            return pub

    def retry_publication(self, pub_id: str) -> Publication:
        with self._session_factory() as db:
            pub = db.get(Publication, pub_id)
            if pub is None:
                raise NotFoundError(f"Publication {pub_id!r} not found")
            if pub.status not in RETRYABLE_STATUSES:
                raise ConflictError(
                    f"Cannot retry publication in status {pub.status!r}; "
                    f"expected one of {sorted(RETRYABLE_STATUSES)}."
                )
            # Preserve remote_video_id, remote_url, and steps_completed for idempotent resume.
            pub.status = "scheduled"
            pub.attempts = 0
            pub.next_retry_at = None
            pub.upload_started_at = None
            pub.last_error = None
            pub.updated_at = utc_now()
            db.commit()
            db.refresh(pub)
            return pub

    @staticmethod
    def _assert_content_matches_platform(content_type: str, platform: str) -> None:
        if platform == "youtube" and content_type not in {"youtube_long", "youtube_short"}:
            raise ValidationError(
                f"content_type {content_type!r} is incompatible with platform 'youtube'"
            )
        if platform == "tiktok" and content_type != "tiktok":
            raise ValidationError(
                f"content_type {content_type!r} is incompatible with platform 'tiktok'"
            )
