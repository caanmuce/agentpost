from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class AssetMetadata:
    uri: str
    filename: str
    size_bytes: int
    extension: str


@dataclass(frozen=True)
class ResolvedSubtitle:
    path: Path
    language: str = "es"
    name: str = "Subtitles"


@dataclass(frozen=True)
class ResolvedAssets:
    video_path: Path
    thumbnail_path: Path | None = None
    subtitles: list[ResolvedSubtitle] = field(default_factory=list)


@runtime_checkable
class AssetSource(Protocol):
    """Protocol implemented by local and remote asset backends."""

    def supports(self, uri: str) -> bool: ...

    def validate(self, uri: str) -> AssetMetadata: ...

    def materialize(self, uri: str, dest_dir: Path) -> Path: ...
