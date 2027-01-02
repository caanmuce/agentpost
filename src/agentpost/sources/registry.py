from __future__ import annotations

import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from agentpost.config import Settings
from agentpost.core.errors import ValidationError
from agentpost.core.validation import (
    TIKTOK_VIDEO_EXTENSIONS,
    YOUTUBE_MAX_THUMBNAIL_BYTES,
    YOUTUBE_THUMBNAIL_EXTENSIONS,
    YOUTUBE_VIDEO_EXTENSIONS,
)
from agentpost.sources.base import AssetMetadata, AssetSource, ResolvedAssets, ResolvedSubtitle
from agentpost.sources.gdrive import GoogleDriveSource
from agentpost.sources.local import LocalFileSource


class AssetResolver:
    """Resolves and validates publication assets across registered AssetSources."""

    def __init__(self, sources: list[AssetSource]) -> None:
        self._sources = list(sources)

    def get_source(self, uri: str) -> AssetSource:
        for src in self._sources:
            if src.supports(uri):
                return src
        raise ValidationError(f"No asset source registered for URI: {uri!r}")

    def validate_uri(self, uri: str) -> AssetMetadata:
        return self.get_source(uri).validate(uri)

    def validate_publication_assets(self, pub: Any) -> list[str]:
        errors: list[str] = []
        if not pub.video_source:
            errors.append("video_source is required")
        else:
            try:
                vmeta = self.validate_uri(pub.video_source)
                if pub.content_type == "tiktok" and vmeta.extension not in TIKTOK_VIDEO_EXTENSIONS:
                    errors.append(
                        f"TikTok video must be .mp4 or .mov (got {vmeta.extension or 'none'})"
                    )
                elif (
                    pub.content_type in {"youtube_long", "youtube_short"}
                    and vmeta.extension
                    and vmeta.extension not in YOUTUBE_VIDEO_EXTENSIONS
                ):
                    errors.append(f"Unsupported YouTube video extension: {vmeta.extension}")
            except ValidationError as exc:
                errors.append(f"Video asset invalid: {exc}")

        if pub.thumbnail_source:
            try:
                tmeta = self.validate_uri(pub.thumbnail_source)
                if tmeta.extension not in YOUTUBE_THUMBNAIL_EXTENSIONS:
                    errors.append(
                        f"Thumbnail must be .jpg, .jpeg, or .png (got {tmeta.extension or 'none'})"
                    )
                if tmeta.size_bytes > YOUTUBE_MAX_THUMBNAIL_BYTES:
                    errors.append(
                        f"Thumbnail exceeds 2 MB limit ({tmeta.size_bytes} bytes)"
                    )
            except ValidationError as exc:
                errors.append(f"Thumbnail asset invalid: {exc}")

        for sub in pub.subtitles or []:
            src_uri = sub.get("source") if isinstance(sub, dict) else None
            if not src_uri:
                errors.append("Subtitle entry is missing 'source'")
                continue
            try:
                smeta = self.validate_uri(src_uri)
                if smeta.extension not in {".srt", ".vtt", ".sbv"}:
                    errors.append(f"Unsupported subtitle extension: {smeta.extension}")
            except ValidationError as exc:
                errors.append(f"Subtitle asset invalid: {exc}")

        return errors

    @contextmanager
    def resolve_for_publication(self, pub: Any) -> Iterator[ResolvedAssets]:
        """Materialize all assets into a temporary directory that is ALWAYS cleaned up on exit."""
        with tempfile.TemporaryDirectory(prefix="agentpost_assets_") as tmp:
            dest_dir = Path(tmp)
            video_path = self.get_source(pub.video_source).materialize(pub.video_source, dest_dir)

            thumb_path: Path | None = None
            if pub.thumbnail_source:
                thumb_path = self.get_source(pub.thumbnail_source).materialize(
                    pub.thumbnail_source, dest_dir
                )

            resolved_subs: list[ResolvedSubtitle] = []
            for sub in pub.subtitles or []:
                src_uri = sub["source"]
                sub_path = self.get_source(src_uri).materialize(src_uri, dest_dir)
                resolved_subs.append(
                    ResolvedSubtitle(
                        path=sub_path,
                        language=str(sub.get("language") or "es"),
                        name=str(sub.get("name") or "Subtitles"),
                    )
                )

            yield ResolvedAssets(
                video_path=video_path,
                thumbnail_path=thumb_path,
                subtitles=resolved_subs,
            )


def build_default_resolver(settings: Settings) -> AssetResolver:
    """Create the default AssetResolver with LocalFileSource and GoogleDriveSource."""
    return AssetResolver([LocalFileSource(settings), GoogleDriveSource(settings)])
