"""Pluggable asset sources (local filesystem and Google Drive)."""

from agentpost.sources.base import AssetMetadata, AssetSource, ResolvedAssets, ResolvedSubtitle
from agentpost.sources.gdrive import GoogleDriveSource, extract_gdrive_file_id
from agentpost.sources.local import LocalFileSource
from agentpost.sources.registry import AssetResolver, build_default_resolver

__all__ = [
    "AssetMetadata",
    "AssetResolver",
    "AssetSource",
    "GoogleDriveSource",
    "LocalFileSource",
    "ResolvedAssets",
    "ResolvedSubtitle",
    "build_default_resolver",
    "extract_gdrive_file_id",
]
