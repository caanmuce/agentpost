from __future__ import annotations

import csv
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select

from agentpost.core.errors import AgentPostError, ValidationError
from agentpost.core.publications import PublicationCreate, PublicationService
from agentpost.core.validation import (
    ensure_aware_utc,
    validate_iana_timezone,
    validate_publication_metadata,
)
from agentpost.db.models import Publication

SPANISH_MONTHS: dict[str, int] = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}

SKIP_STATES = frozenset(
    {"publicado", "completado", "cancelado", "omitido", "published", "canceled"}
)
ACTIVE_STATES = frozenset(
    {"pendiente", "programado", "borrador", "listo", "en cola", "scheduled", "draft", "pending"}
)

_SECTION_RE = re.compile(
    r"^##\s+(\d{1,2})\s+([A-Za-zÁÉÍÓÚáéíóúñÑ]+)\.?\s*[·\-–—:]\s*(.+)$",
    re.MULTILINE,
)


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def normalize_slug(value: str) -> str:
    """Normalize a title or label into a clean ASCII lowercase slug."""
    ascii_text = _strip_accents(value).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug or "untitled"


def make_source_key(channel_slug: str, content_type: str, day_iso: str, slug: str) -> str:
    """Build a deterministic idempotency key for imported calendar entries."""
    return f"{day_iso}:{channel_slug}:{content_type}:{normalize_slug(slug)}"


@dataclass
class ImportReport:
    created: int = 0
    updated: int = 0
    drafts: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in {"1", "true", "yes", "si", "sí", "y"}


def _parse_datetime(raw: str, tz_name: str) -> datetime:
    tz = validate_iana_timezone(tz_name)
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError(f"Invalid ISO datetime {raw!r}") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValidationError(
            f"scheduled_at {raw!r} must include an explicit timezone offset "
            "(naive datetime rejected)"
        )
    # Validate tz_name was valid; keep dt aware (converted to UTC downstream)
    _ = tz
    return ensure_aware_utc(dt)


def _parse_hhmm(raw: str) -> tuple[int, int]:
    parts = raw.strip().split(":")
    if len(parts) != 2:
        raise ValidationError(f"Invalid HH:MM time string: {raw!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValidationError(f"Time out of range: {raw!r}")
    return hour, minute


def _extract_field(block: str, label: str) -> str:
    pattern = re.compile(
        rf"^\*\*{re.escape(label)}:\*\*\s*(.+)$",
        re.IGNORECASE | re.MULTILINE,
    )
    match = pattern.search(block)
    return match.group(1).strip() if match else ""


def _extract_fenced_description(block: str) -> str:
    match = re.search(r"```[^\n]*\n(.*?)```", block, re.DOTALL)
    return match.group(1).strip() if match else ""


def _resolve_assets_for_slug(
    slug: str,
    assets_map: dict[str, dict[str, str]] | None,
    assets_dir: Path | None,
) -> dict[str, str | None]:
    resolved: dict[str, str | None] = {
        "video": None,
        "short_video": None,
        "thumbnail": None,
        "subtitle": None,
    }
    if assets_map and slug in assets_map:
        entry = assets_map[slug]
        for key in resolved:
            if entry.get(key):
                resolved[key] = str(entry[key])

    if assets_dir is not None and assets_dir.is_dir():
        if not resolved["video"]:
            for ext in (".mp4", ".mov", ".mkv"):
                candidate = assets_dir / f"{slug}{ext}"
                if candidate.is_file():
                    resolved["video"] = str(candidate)
                    break
        if not resolved["short_video"]:
            for suffix in ("_short", "-short"):
                for ext in (".mp4", ".mov"):
                    candidate = assets_dir / f"{slug}{suffix}{ext}"
                    if candidate.is_file():
                        resolved["short_video"] = str(candidate)
                        break
                if resolved["short_video"]:
                    break
        if not resolved["thumbnail"]:
            for ext in (".jpg", ".jpeg", ".png"):
                candidate = assets_dir / f"{slug}{ext}"
                if candidate.is_file():
                    resolved["thumbnail"] = str(candidate)
                    break
        if not resolved["subtitle"]:
            candidate = assets_dir / f"{slug}.srt"
            if candidate.is_file():
                resolved["subtitle"] = str(candidate)

    return resolved


class ScheduleImporter:
    """Imports publication schedules from JSON, CSV, or Metricool-style Markdown."""

    def __init__(self, service: PublicationService) -> None:
        self._service = service

    def import_file(
        self,
        path: Path,
        *,
        fmt: Literal["auto", "json", "csv", "markdown"] = "auto",
        dry_run: bool = True,
        source_validator: Any = None,
        **opts: Any,
    ) -> ImportReport:
        resolved_fmt = self._detect_format(path) if fmt == "auto" else fmt
        if resolved_fmt == "json":
            items, report = self._parse_json(path)
        elif resolved_fmt == "csv":
            items, report = self._parse_csv(path)
        elif resolved_fmt == "markdown":
            items, report = self._parse_markdown(path, **opts)
        else:
            raise ValidationError(f"Unsupported import format: {resolved_fmt!r}")

        self._apply_items(
            items, report, dry_run=dry_run, source_validator=source_validator
        )
        return report

    @staticmethod
    def _detect_format(path: Path) -> Literal["json", "csv", "markdown"]:
        suffix = path.suffix.lower()
        if suffix == ".json":
            return "json"
        if suffix == ".csv":
            return "csv"
        if suffix in {".md", ".markdown"}:
            return "markdown"
        raise ValidationError(f"Cannot infer schedule format from extension {suffix!r}")

    def _apply_items(
        self,
        items: list[PublicationCreate],
        report: ImportReport,
        *,
        dry_run: bool,
        source_validator: Any = None,
    ) -> None:
        channels = {ch.slug: ch for ch in self._service.list_channels()}
        with self._service._session_factory() as db:
            existing_keys = set(db.scalars(select(Publication.idempotency_key)).all())

        for item in items:
            if item.channel_slug not in channels:
                report.errors.append(
                    f"[{item.idempotency_key}] Unknown channel_slug {item.channel_slug!r}"
                )
                continue
            if source_validator is not None:
                try:
                    source_validator(item.video_source)
                    source_validator(item.thumbnail_source)
                    for sub in item.subtitles or []:
                        if isinstance(sub, dict):
                            source_validator(sub.get("source"))
                except AgentPostError as exc:
                    report.errors.append(f"[{item.idempotency_key}] {exc}")
                    continue
            errors = validate_publication_metadata(item)
            if errors:
                report.errors.append(f"[{item.idempotency_key}] {'; '.join(errors)}")
                continue

            is_update = item.idempotency_key in existing_keys
            if dry_run:
                if is_update:
                    report.updated += 1
                else:
                    report.created += 1
                if item.status == "draft":
                    report.drafts += 1
                continue

            try:
                self._service.schedule_publication(item)
                if is_update:
                    report.updated += 1
                else:
                    report.created += 1
                    existing_keys.add(item.idempotency_key)
                if item.status == "draft":
                    report.drafts += 1
            except AgentPostError as exc:
                report.errors.append(f"[{item.idempotency_key}] {exc}")

    def _parse_json(self, path: Path) -> tuple[list[PublicationCreate], ImportReport]:
        report = ImportReport()
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            report.errors.append("JSON schedule must be a top-level array")
            return [], report

        items: list[PublicationCreate] = []
        for idx, entry in enumerate(raw):
            try:
                tz_name = str(entry.get("timezone", "America/Bogota"))
                entry_copy = dict(entry)
                if isinstance(entry_copy.get("scheduled_at"), str):
                    entry_copy["scheduled_at"] = _parse_datetime(
                        entry_copy["scheduled_at"], tz_name
                    )
                items.append(PublicationCreate.model_validate(entry_copy))
            except Exception as exc:
                report.errors.append(f"Row {idx}: {exc}")
        return items, report

    def _parse_csv(self, path: Path) -> tuple[list[PublicationCreate], ImportReport]:
        report = ImportReport()
        items: list[PublicationCreate] = []
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for idx, row in enumerate(reader, start=1):
                try:
                    tz_name = (row.get("timezone") or "America/Bogota").strip()
                    scheduled_at = _parse_datetime(row["scheduled_at"], tz_name)
                    tags = [t.strip() for t in (row.get("tags") or "").split(";") if t.strip()]
                    hashtags = [
                        h.strip() for h in (row.get("hashtags") or "").split(";") if h.strip()
                    ]
                    sub_src = (row.get("subtitle_source") or "").strip()
                    subtitles = (
                        [{"source": sub_src, "language": "es", "name": "Español"}]
                        if sub_src
                        else []
                    )
                    video_source = (row.get("video_source") or "").strip()
                    status: Literal["draft", "scheduled"] = "scheduled" if video_source else "draft"
                    if not video_source:
                        report.warnings.append(
                            f"Row {idx} ({row.get('idempotency_key')}): missing video_source; "
                            "importing as draft"
                        )
                    items.append(
                        PublicationCreate(
                            idempotency_key=row["idempotency_key"].strip(),
                            channel_slug=row["channel_slug"].strip(),
                            content_type=row["content_type"].strip(),  # type: ignore[arg-type]
                            scheduled_at=scheduled_at,
                            timezone=tz_name,
                            title=row["title"].strip(),
                            description=(row.get("description") or "").strip(),
                            tags=tags,
                            hashtags=hashtags,
                            video_source=video_source,
                            thumbnail_source=(row.get("thumbnail_source") or "").strip() or None,
                            subtitles=subtitles,
                            privacy=(row.get("privacy") or "public").strip(),  # type: ignore[arg-type]
                            synthetic_content=_parse_bool(row.get("synthetic_content")),
                            status=status,
                        )
                    )
                except Exception as exc:
                    report.errors.append(f"CSV row {idx}: {exc}")
        return items, report

    def _parse_markdown(
        self,
        path: Path,
        *,
        year: int | None = None,
        timezone: str = "America/Bogota",
        youtube_channel: str | None = None,
        tiktok_channel: str | None = None,
        long_time: str = "16:00",
        short_time: str = "18:00",
        assets_map: dict[str, dict[str, str]] | Path | str | None = None,
        assets_dir: Path | str | None = None,
    ) -> tuple[list[PublicationCreate], ImportReport]:
        report = ImportReport()
        tz = validate_iana_timezone(timezone)
        target_year = year or datetime.now(tz).year
        long_h, long_m = _parse_hhmm(long_time)
        short_h, short_m = _parse_hhmm(short_time)

        loaded_map: dict[str, dict[str, str]] | None = None
        if isinstance(assets_map, (Path, str)):
            loaded_map = json.loads(Path(assets_map).read_text(encoding="utf-8"))
        elif isinstance(assets_map, dict):
            loaded_map = assets_map

        resolved_dir = Path(assets_dir) if assets_dir is not None else None
        text = path.read_text(encoding="utf-8")
        matches = list(_SECTION_RE.finditer(text))
        items: list[PublicationCreate] = []

        for idx, match in enumerate(matches):
            day = int(match.group(1))
            month_raw = _strip_accents(match.group(2)).lower()[:4]
            month = SPANISH_MONTHS.get(month_raw) or SPANISH_MONTHS.get(month_raw[:3])
            name = match.group(3).strip()
            if month is None:
                report.errors.append(f"Section {name!r}: unrecognized Spanish month {month_raw!r}")
                continue

            start = match.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            block = text[start:end]

            estado_raw = _extract_field(block, "Estado")
            estado_norm = _strip_accents(estado_raw).lower().strip()
            if estado_norm in SKIP_STATES:
                report.skipped += 1
                report.warnings.append(
                    f"Skipped {name!r} ({day} {month_raw}): **Estado:** is {estado_raw!r}"
                )
                continue
            if estado_norm and estado_norm not in ACTIVE_STATES:
                report.warnings.append(
                    f"Section {name!r}: unrecognized **Estado:** value {estado_raw!r}; "
                    "importing anyway"
                )

            slug = normalize_slug(name)
            day_iso = f"{target_year:04d}-{month:02d}-{day:02d}"
            long_dt = datetime(target_year, month, day, long_h, long_m, tzinfo=tz)
            short_dt = datetime(target_year, month, day, short_h, short_m, tzinfo=tz)

            long_title = _extract_field(block, "Título") or name
            short_title = _extract_field(block, "Título short y TikTok") or f"{long_title} #Shorts"
            hashtags_raw = _extract_field(block, "Hashtags short y TikTok")
            hashtags = [h.strip() for h in hashtags_raw.split() if h.strip()]

            full_desc = _extract_fenced_description(block)
            first_para = full_desc.split("\n\n", 1)[0].strip() if full_desc else ""
            assets = _resolve_assets_for_slug(slug, loaded_map, resolved_dir)

            if youtube_channel:
                long_video = assets["video"] or ""
                long_status: Literal["draft", "scheduled"] = "scheduled" if long_video else "draft"
                if not long_video:
                    report.warnings.append(
                        f"{day_iso} ({slug}) youtube_long: no video asset resolved; "
                        "importing as draft"
                    )
                subtitles = (
                    [{"source": assets["subtitle"], "language": "es", "name": "Español"}]
                    if assets["subtitle"]
                    else []
                )
                items.append(
                    PublicationCreate(
                        idempotency_key=make_source_key(
                            youtube_channel, "youtube_long", day_iso, slug
                        ),
                        channel_slug=youtube_channel,
                        content_type="youtube_long",
                        scheduled_at=long_dt,
                        timezone=timezone,
                        title=long_title,
                        description=full_desc,
                        hashtags=hashtags,
                        video_source=long_video,
                        thumbnail_source=assets["thumbnail"],
                        subtitles=subtitles,
                        status=long_status,
                    )
                )

                short_video = assets["short_video"] or ""
                short_status: Literal["draft", "scheduled"] = (
                    "scheduled" if short_video else "draft"
                )
                if not short_video:
                    report.warnings.append(
                        f"{day_iso} ({slug}) youtube_short: no short video resolved; "
                        "importing as draft"
                    )
                short_desc = "\n\n".join(p for p in [first_para, " ".join(hashtags)] if p)
                items.append(
                    PublicationCreate(
                        idempotency_key=make_source_key(
                            youtube_channel, "youtube_short", day_iso, slug
                        ),
                        channel_slug=youtube_channel,
                        content_type="youtube_short",
                        scheduled_at=short_dt,
                        timezone=timezone,
                        title=short_title,
                        description=short_desc,
                        hashtags=hashtags,
                        video_source=short_video,
                        status=short_status,
                    )
                )

            if tiktok_channel:
                tt_video = assets["short_video"] or ""
                tt_status: Literal["draft", "scheduled"] = "scheduled" if tt_video else "draft"
                if not tt_video:
                    report.warnings.append(
                        f"{day_iso} ({slug}) tiktok: no short video resolved; importing as draft"
                    )
                items.append(
                    PublicationCreate(
                        idempotency_key=make_source_key(tiktok_channel, "tiktok", day_iso, slug),
                        channel_slug=tiktok_channel,
                        content_type="tiktok",
                        scheduled_at=short_dt,
                        timezone=timezone,
                        title=short_title,
                        description=first_para,
                        hashtags=hashtags,
                        video_source=tt_video,
                        status=tt_status,
                    )
                )

        return items, report
