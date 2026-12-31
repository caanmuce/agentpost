from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from agentpost.core.errors import ValidationError

YOUTUBE_MAX_TITLE_CHARS = 100
YOUTUBE_MAX_DESCRIPTION_CHARS = 5000
YOUTUBE_MAX_TAGS_TOTAL_CHARS = 500
TIKTOK_MAX_CAPTION_CHARS = 2200
YOUTUBE_MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024
YOUTUBE_THUMBNAIL_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png"})
TIKTOK_VIDEO_EXTENSIONS = frozenset({".mp4", ".mov"})
YOUTUBE_VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".webm", ".avi"})

VALID_CONTENT_TYPES = frozenset({"youtube_long", "youtube_short", "tiktok"})
VALID_PRIVACY_VALUES = frozenset({"public", "unlisted", "private"})


class _PublicationLike(Protocol):
    content_type: str
    scheduled_at: datetime
    timezone: str
    title: str
    description: str
    tags: list[str]
    hashtags: list[str]
    privacy: str
    video_source: str


def validate_iana_timezone(tz_name: str) -> ZoneInfo:
    """Validate and return a ZoneInfo object for an IANA timezone name."""
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ValidationError(f"Invalid IANA timezone: {tz_name!r}") from exc


def ensure_aware_utc(dt: datetime) -> datetime:
    """Validate that a datetime is timezone-aware and normalize it to UTC."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValidationError(
            "scheduled_at must be timezone-aware (naive datetime objects are not allowed)"
        )
    return dt.astimezone(UTC)


def format_tiktok_caption(description: str, hashtags: list[str]) -> str:
    """Combine TikTok description and hashtags into the final caption string."""
    parts: list[str] = []
    if description.strip():
        parts.append(description.strip())
    cleaned_tags = [
        tag if tag.startswith("#") else f"#{tag}"
        for raw in hashtags
        if (tag := raw.strip())
    ]
    if cleaned_tags:
        parts.append(" ".join(cleaned_tags))
    return "\n\n".join(parts)


def validate_publication_metadata(pub: _PublicationLike | Any) -> list[str]:
    """Return a list of validation error messages for a publication's metadata."""
    errors: list[str] = []

    if pub.content_type not in VALID_CONTENT_TYPES:
        errors.append(f"Unsupported content_type: {pub.content_type!r}")

    if pub.privacy not in VALID_PRIVACY_VALUES:
        errors.append(f"Unsupported privacy value: {pub.privacy!r}")

    try:
        validate_iana_timezone(pub.timezone)
    except ValidationError as exc:
        errors.append(str(exc))

    try:
        ensure_aware_utc(pub.scheduled_at)
    except ValidationError as exc:
        errors.append(str(exc))

    title = (pub.title or "").strip()
    if not title:
        errors.append("Title must not be empty")

    if pub.content_type in {"youtube_long", "youtube_short"}:
        if len(title) > YOUTUBE_MAX_TITLE_CHARS:
            errors.append(
                f"YouTube title exceeds {YOUTUBE_MAX_TITLE_CHARS} characters "
                f"({len(title)} chars)"
            )
        description = pub.description or ""
        if len(description) > YOUTUBE_MAX_DESCRIPTION_CHARS:
            errors.append(
                f"YouTube description exceeds {YOUTUBE_MAX_DESCRIPTION_CHARS} characters "
                f"({len(description)} chars)"
            )
        tags = pub.tags or []
        total_tags_len = sum(len(t) for t in tags) + max(0, len(tags) - 1)
        if total_tags_len > YOUTUBE_MAX_TAGS_TOTAL_CHARS:
            errors.append(
                f"YouTube total tags length exceeds {YOUTUBE_MAX_TAGS_TOTAL_CHARS} characters "
                f"({total_tags_len} chars)"
            )
    elif pub.content_type == "tiktok":
        caption = format_tiktok_caption(pub.description or "", pub.hashtags or [])
        if len(caption) > TIKTOK_MAX_CAPTION_CHARS:
            errors.append(
                f"TikTok caption + hashtags exceeds {TIKTOK_MAX_CAPTION_CHARS} characters "
                f"({len(caption)} chars)"
            )

    return errors
