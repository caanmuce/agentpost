from __future__ import annotations

import logging
import sys
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from mcp.server.mcpserver import MCPServer

from agentpost.adapters.registry import build_default_adapter_registry
from agentpost.config import Settings
from agentpost.core.errors import ValidationError
from agentpost.core.importers import ScheduleImporter
from agentpost.core.publications import PublicationCreate, PublicationService, PublicationUpdate
from agentpost.core.quota import QuotaTracker, utc_day_key
from agentpost.core.validation import ensure_aware_utc, validate_publication_metadata
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.db.models import Channel, Publication
from agentpost.sources.registry import build_default_resolver


def configure_stdio_logging() -> None:
    """Route all Python logs, SQLAlchemy logs, and warnings to stderr so stdio stays clean."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, logging.StreamHandler) and handler.stream is sys.stdout:
            handler.setStream(sys.stderr)
    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stderr,
        format="%(levelname)s [%(name)s] %(message)s",
        force=True,
    )
    for logger_name in ("sqlalchemy", "sqlalchemy.engine", "mcp"):
        logger = logging.getLogger(logger_name)
        for handler in list(logger.handlers):
            if isinstance(handler, logging.StreamHandler) and handler.stream is sys.stdout:
                handler.setStream(sys.stderr)
    logging.captureWarnings(True)

    def _stderr_showwarning(
        message: Warning | str,
        category: type[Warning],
        filename: str,
        lineno: int,
        file: Any = None,
        line: str | None = None,
    ) -> None:
        target = sys.stderr if file is None or file is sys.stdout else file
        target.write(warnings.formatwarning(message, category, filename, lineno, line))

    warnings.showwarning = _stderr_showwarning


def validate_mcp_file_path(raw_path: str, settings: Settings) -> Path:
    """Validate a local file path passed to an MCP tool against sensitive and allowed dirs."""
    from agentpost.sources.local import _uri_to_local_path

    resolved = _uri_to_local_path(raw_path).resolve()

    # Always block access to credentials_dir, profiles_dir, and settings.data_dir (symlink-safe)
    cred_dir = settings.credentials_dir.expanduser().resolve()
    prof_dir = settings.profiles_dir.expanduser().resolve()
    data_dir = settings.data_dir.expanduser().resolve()
    if resolved.is_relative_to(cred_dir):
        raise ValidationError("Access to credentials directory is forbidden from MCP tools")
    if resolved.is_relative_to(prof_dir):
        raise ValidationError("Access to browser profiles directory is forbidden from MCP tools")
    if resolved.is_relative_to(data_dir):
        raise ValidationError("Access to AgentPost data directory is forbidden from MCP tools")

    if settings.allowed_media_dirs:
        allowed = [d.expanduser().resolve() for d in settings.allowed_media_dirs]
        if not any(resolved.is_relative_to(root) for root in allowed):
            raise ValidationError(
                f"Path {resolved} is outside AGENTPOST_ALLOWED_MEDIA_DIRS"
            )
    return resolved


def _validate_optional_source_uri(uri: str | None, settings: Settings) -> None:
    if not uri:
        return
    stripped = uri.strip()
    if not stripped:
        return
    if stripped.startswith(("gdrive://", "http://", "https://")):
        from agentpost.sources.gdrive import extract_gdrive_file_id

        extract_gdrive_file_id(stripped)
        return
    validate_mcp_file_path(stripped, settings)


def _parse_iso_aware(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError(f"Invalid ISO-8601 datetime: {value!r}") from exc
    return ensure_aware_utc(dt)


def _serialize_channel(
    ch: Channel, quota: QuotaTracker, day_utc: str
) -> dict[str, Any]:
    used = quota.get_used(ch.id, day_utc=day_utc)
    remaining = quota.get_remaining(ch, day_utc=day_utc)
    return {
        "id": ch.id,
        "slug": ch.slug,
        "platform": ch.platform,
        "adapter_mode": ch.adapter_mode,
        "display_name": ch.display_name,
        "daily_quota_limit": ch.daily_quota_limit,
        "quota_used_today": used,
        "quota_remaining_today": remaining,
    }


def _serialize_publication(
    pub: Publication, *, include_runs: bool = False
) -> dict[str, Any]:
    tz = ZoneInfo(pub.timezone)
    sched_utc = pub.scheduled_at.astimezone(UTC)
    sched_local = sched_utc.astimezone(tz)
    data: dict[str, Any] = {
        "id": pub.id,
        "idempotency_key": pub.idempotency_key,
        "channel_id": pub.channel_id,
        "channel_slug": pub.channel.slug if pub.channel else None,
        "content_type": pub.content_type,
        "status": pub.status,
        "scheduled_at_utc": sched_utc.isoformat(),
        "scheduled_at_local": sched_local.isoformat(),
        "timezone": pub.timezone,
        "title": pub.title,
        "description": pub.description,
        "tags": list(pub.tags or []),
        "hashtags": list(pub.hashtags or []),
        "privacy": pub.privacy,
        "synthetic_content": pub.synthetic_content,
        "made_for_kids": pub.made_for_kids,
        "video_source": pub.video_source,
        "thumbnail_source": pub.thumbnail_source,
        "subtitles": list(pub.subtitles or []),
        "remote_video_id": pub.remote_video_id,
        "remote_url": pub.remote_url,
        "steps_completed": list(pub.steps_completed or []),
        "attempts": pub.attempts,
        "max_attempts": pub.max_attempts,
        "next_retry_at": pub.next_retry_at.astimezone(UTC).isoformat()
        if pub.next_retry_at
        else None,
        "last_error": pub.last_error,
    }
    if include_runs:
        data["upload_runs"] = [
            {
                "id": run.id,
                "adapter": run.adapter,
                "started_at": run.started_at.astimezone(UTC).isoformat(),
                "finished_at": run.finished_at.astimezone(UTC).isoformat()
                if run.finished_at
                else None,
                "outcome": run.outcome,
                "steps_completed": list(run.steps_completed or []),
                "error_message": run.error_message,
                "quota_cost": run.quota_cost,
            }
            for run in (pub.upload_runs or [])
        ]
    return data


def create_mcp_server(settings: Settings) -> MCPServer:
    """Create and configure the AgentPost MCPServer with all 10 scheduling tools."""
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    session_factory = make_session_factory(engine)
    pub_service = PublicationService(session_factory)
    quota_tracker = QuotaTracker(session_factory)
    importer = ScheduleImporter(pub_service)
    resolver = build_default_resolver(settings)
    adapters = build_default_adapter_registry(settings)

    mcp = MCPServer("AgentPost")

    @mcp.tool()
    def list_channels() -> dict[str, Any]:
        """List configured YouTube and TikTok channels with daily quota status (never secrets)."""
        day = utc_day_key()
        channels = pub_service.list_channels()
        return {"channels": [_serialize_channel(ch, quota_tracker, day) for ch in channels]}

    @mcp.tool()
    def list_publications(
        status: str | None = None,
        channel_slug: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        """List scheduled, published, or failed publications with optional filters."""
        from_dt = _parse_iso_aware(from_date) if from_date else None
        to_dt = _parse_iso_aware(to_date) if to_date else None
        pubs = pub_service.list_publications(
            status=status,
            channel_slug=channel_slug,
            from_date=from_dt,
            to_date=to_dt,
        )
        return {"publications": [_serialize_publication(p) for p in pubs]}

    @mcp.tool()
    def get_publication(publication_id: str) -> dict[str, Any]:
        """Get full details and recent UploadRun history for a publication."""
        pub = pub_service.get_publication(publication_id)
        return _serialize_publication(pub, include_runs=True)

    @mcp.tool()
    def schedule_publication(
        channel_slug: str,
        content_type: Literal["youtube_long", "youtube_short", "tiktok"],
        scheduled_at: str,
        title: str,
        description: str = "",
        video_source: str = "",
        idempotency_key: str | None = None,
        timezone: str | None = None,
        tags: list[str] | None = None,
        hashtags: list[str] | None = None,
        thumbnail_source: str | None = None,
        subtitles: list[dict[str, Any]] | None = None,
        privacy: Literal["public", "unlisted", "private"] = "public",
        synthetic_content: bool = False,
        made_for_kids: bool = False,
        category_id: str | None = None,
        language: str = "es",
        status: Literal["draft", "scheduled"] = "scheduled",
    ) -> dict[str, Any]:
        """Validate and schedule (or upsert by idempotency_key) a publication."""
        _validate_optional_source_uri(video_source, settings)
        _validate_optional_source_uri(thumbnail_source, settings)
        for sub in subtitles or []:
            _validate_optional_source_uri(sub.get("source"), settings)

        sched_dt = _parse_iso_aware(scheduled_at)
        key = (
            idempotency_key
            or f"{sched_dt.date().isoformat()}:{channel_slug}:{content_type}:{title[:32]}"
        )
        payload = PublicationCreate(
            idempotency_key=key,
            channel_slug=channel_slug,
            content_type=content_type,
            scheduled_at=sched_dt,
            timezone=timezone or settings.timezone,
            title=title,
            description=description,
            video_source=video_source,
            thumbnail_source=thumbnail_source,
            subtitles=subtitles or [],
            tags=tags or [],
            hashtags=hashtags or [],
            privacy=privacy,
            synthetic_content=synthetic_content,
            made_for_kids=made_for_kids,
            category_id=category_id,
            language=language,
            status=status,
        )
        pub = pub_service.schedule_publication(payload)
        loaded = pub_service.get_publication(pub.id)
        return _serialize_publication(loaded)

    @mcp.tool()
    def import_schedule(
        file_path: str,
        format: Literal["auto", "json", "csv", "markdown"] = "auto",
        dry_run: bool = True,
        year: int | None = None,
        youtube_channel: str | None = None,
        tiktok_channel: str | None = None,
        assets_dir: str | None = None,
    ) -> dict[str, Any]:
        """Bulk-import a JSON, CSV, or Metricool-style Markdown schedule."""
        validated_file = validate_mcp_file_path(file_path, settings)
        opts: dict[str, Any] = {}
        if year is not None:
            opts["year"] = year
        if youtube_channel is not None:
            opts["youtube_channel"] = youtube_channel
        if tiktok_channel is not None:
            opts["tiktok_channel"] = tiktok_channel
        if assets_dir is not None:
            opts["assets_dir"] = validate_mcp_file_path(assets_dir, settings)

        report = importer.import_file(
            validated_file,
            fmt=format,
            dry_run=dry_run,
            source_validator=lambda uri: _validate_optional_source_uri(uri, settings),
            **opts,
        )
        return {
            "dry_run": dry_run,
            "created": report.created,
            "updated": report.updated,
            "drafts": report.drafts,
            "skipped": report.skipped,
            "warnings": report.warnings,
            "errors": report.errors,
        }

    @mcp.tool()
    def validate_publication(publication_id: str) -> dict[str, Any]:
        """Validate a publication's metadata and asset accessibility without uploading."""
        pub = pub_service.get_publication(publication_id)
        _validate_optional_source_uri(pub.video_source, settings)
        _validate_optional_source_uri(pub.thumbnail_source, settings)
        for sub in pub.subtitles or []:
            if isinstance(sub, dict):
                _validate_optional_source_uri(sub.get("source"), settings)
        errors = list(validate_publication_metadata(pub))
        errors.extend(resolver.validate_publication_assets(pub))
        adapter = adapters.get(pub.channel.platform, pub.channel.adapter_mode)
        est_quota = adapter.estimate_quota_cost(pub)
        return {
            "publication_id": pub.id,
            "valid": len(errors) == 0,
            "errors": errors,
            "estimated_quota_cost": est_quota,
        }

    @mcp.tool()
    def update_publication(
        publication_id: str,
        title: str | None = None,
        description: str | None = None,
        scheduled_at: str | None = None,
        timezone: str | None = None,
        tags: list[str] | None = None,
        hashtags: list[str] | None = None,
        privacy: Literal["public", "unlisted", "private"] | None = None,
        video_source: str | None = None,
        thumbnail_source: str | None = None,
        status: Literal["draft", "scheduled"] | None = None,
    ) -> dict[str, Any]:
        """Update metadata or reschedule a mutable publication."""
        _validate_optional_source_uri(video_source, settings)
        _validate_optional_source_uri(thumbnail_source, settings)
        patch_kwargs: dict[str, Any] = {}
        if title is not None:
            patch_kwargs["title"] = title
        if description is not None:
            patch_kwargs["description"] = description
        if scheduled_at is not None:
            patch_kwargs["scheduled_at"] = _parse_iso_aware(scheduled_at)
        if timezone is not None:
            patch_kwargs["timezone"] = timezone
        if tags is not None:
            patch_kwargs["tags"] = tags
        if hashtags is not None:
            patch_kwargs["hashtags"] = hashtags
        if privacy is not None:
            patch_kwargs["privacy"] = privacy
        if video_source is not None:
            patch_kwargs["video_source"] = video_source
        if thumbnail_source is not None:
            patch_kwargs["thumbnail_source"] = thumbnail_source
        if status is not None:
            patch_kwargs["status"] = status

        pub_service.update_publication(publication_id, PublicationUpdate(**patch_kwargs))
        loaded = pub_service.get_publication(publication_id)
        return _serialize_publication(loaded)

    @mcp.tool()
    def cancel_publication(publication_id: str) -> dict[str, Any]:
        """Cancel a mutable publication."""
        pub_service.cancel_publication(publication_id)
        loaded = pub_service.get_publication(publication_id)
        return _serialize_publication(loaded)

    @mcp.tool()
    def retry_publication(publication_id: str) -> dict[str, Any]:
        """Reset a failed/needs_review/paused_quota publication to scheduled (keeps remote ID)."""
        pub_service.retry_publication(publication_id)
        loaded = pub_service.get_publication(publication_id)
        return _serialize_publication(loaded)

    @mcp.tool()
    def get_quota_status(channel_slug: str | None = None) -> dict[str, Any]:
        """Return remaining daily API quota units and queued publication counts."""
        day = utc_day_key()
        channels = (
            [pub_service.get_channel_by_slug(channel_slug)]
            if channel_slug
            else pub_service.list_channels()
        )
        items = []
        for ch in channels:
            queued = len(pub_service.list_publications(status="scheduled", channel_slug=ch.slug))
            entry = _serialize_channel(ch, quota_tracker, day)
            entry["queued_publications"] = queued
            items.append(entry)
        return {"day_utc": day, "channels": items}

    return mcp


def run_stdio_mcp(settings: Settings) -> None:
    """Run the AgentPost MCP server over stdio with all logs/warnings routed to stderr."""
    configure_stdio_logging()
    server = create_mcp_server(settings)
    server.run(transport="stdio")
