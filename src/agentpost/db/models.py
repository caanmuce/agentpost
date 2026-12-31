from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

STEP_VIDEO_UPLOADED = "video_uploaded"
STEP_THUMBNAIL_SET = "thumbnail_set"
STEP_CAPTIONS_UPLOADED = "captions_uploaded"
STEP_METADATA_UPDATED = "metadata_updated"

VALID_STEPS = frozenset(
    {
        STEP_VIDEO_UPLOADED,
        STEP_THUMBNAIL_SET,
        STEP_CAPTIONS_UPLOADED,
        STEP_METADATA_UPDATED,
    }
)


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(UTC)


def _uuid_str() -> str:
    return str(uuid4())


class UTCDateTime(TypeDecorator[datetime]):
    """SQLAlchemy DateTime type that enforces tz-aware input and always returns UTC."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError(f"Expected datetime, got {type(value).__name__}")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Naive datetime is not allowed; provide a timezone-aware datetime")
        utc_dt = value.astimezone(UTC)
        if dialect.name == "sqlite":
            return utc_dt.replace(tzinfo=None)
        return utc_dt

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Base(DeclarativeBase):
    """Declarative base for AgentPost ORM models."""


class Channel(Base):
    __tablename__ = "channels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    adapter_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    credentials_ref: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    daily_quota_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utc_now)

    publications: Mapped[list[Publication]] = relationship(
        back_populates="channel",
        cascade="all, delete-orphan",
    )
    quota_entries: Mapped[list[QuotaLedger]] = relationship(
        back_populates="channel",
        cascade="all, delete-orphan",
    )


class Publication(Base):
    __tablename__ = "publications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    idempotency_key: Mapped[str] = mapped_column(
        String(255), unique=True, nullable=False, index=True
    )
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="scheduled", index=True
    )
    scheduled_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, index=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="America/Bogota")
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    hashtags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    category_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="es")
    privacy: Mapped[str] = mapped_column(String(32), nullable=False, default="public")
    synthetic_content: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    made_for_kids: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    playlist_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    video_source: Mapped[str] = mapped_column(Text, nullable=False, default="")
    thumbnail_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    subtitles: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    remote_video_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    remote_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps_completed: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    upload_started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utc_now, onupdate=utc_now
    )

    channel: Mapped[Channel] = relationship(back_populates="publications")
    upload_runs: Mapped[list[UploadRun]] = relationship(
        back_populates="publication",
        cascade="all, delete-orphan",
        order_by="UploadRun.started_at.desc()",
    )


class UploadRun(Base):
    __tablename__ = "upload_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    publication_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("publications.id", ondelete="CASCADE"), nullable=False, index=True
    )
    adapter: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    steps_completed: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    quota_cost: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    publication: Mapped[Publication] = relationship(back_populates="upload_runs")


class QuotaLedger(Base):
    __tablename__ = "quota_ledger"
    __table_args__ = (UniqueConstraint("channel_id", "day_utc", name="uq_quota_channel_day"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("channels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    day_utc: Mapped[str] = mapped_column(String(10), nullable=False)
    units_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    channel: Mapped[Channel] = relationship(back_populates="quota_entries")


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utc_now, onupdate=utc_now
    )
