from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlparse

from agentpost.core.errors import ValidationError
from agentpost.sources.base import AssetMetadata

if TYPE_CHECKING:
    from agentpost.config import Settings


def _uri_to_local_path(uri: str) -> Path:
    text = uri.strip()
    if text.startswith("file://"):
        parsed = urlparse(text)
        if parsed.netloc not in {"", "localhost"}:
            raise ValidationError(
                f"Remote file:// host {parsed.netloc!r} is not supported; use a local path"
            )
        raw_path = unquote(parsed.path)
        # Handle Windows file:///C:/... URIs cleanly
        if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
            raw_path = raw_path[1:]
        return Path(raw_path).expanduser()
    return Path(text).expanduser()


def validate_local_file_path(
    raw_path: str,
    settings: Settings | None = None,
    *,
    enforce_allowed_dirs: bool = True,
) -> Path:
    """Resolve a local path/file:// URI and block sensitive AgentPost dirs and disallowed roots."""
    resolved = _uri_to_local_path(raw_path).resolve()

    if settings is not None:
        cred_dir = settings.credentials_dir.expanduser().resolve()
        prof_dir = settings.profiles_dir.expanduser().resolve()
        data_dir = settings.data_dir.expanduser().resolve()
        if resolved.is_relative_to(cred_dir):
            raise ValidationError("Access to credentials directory is forbidden")
        if resolved.is_relative_to(prof_dir):
            raise ValidationError("Access to browser profiles directory is forbidden")
        if resolved.is_relative_to(data_dir):
            raise ValidationError("Access to AgentPost data directory is forbidden")

        if enforce_allowed_dirs and settings.allowed_media_dirs:
            allowed = [d.expanduser().resolve() for d in settings.allowed_media_dirs]
            if not any(resolved.is_relative_to(root) for root in allowed):
                raise ValidationError(
                    f"Path {resolved} is outside AGENTPOST_ALLOWED_MEDIA_DIRS"
                )
    return resolved


class LocalFileSource:
    """AssetSource for local filesystem paths and file:// URIs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    def supports(self, uri: str) -> bool:
        if not uri:
            return False
        if uri.startswith(("gdrive://", "http://", "https://")):
            return False
        return True

    def validate(self, uri: str) -> AssetMetadata:
        path = validate_local_file_path(uri, self._settings)
        if not path.is_file():
            raise ValidationError(f"Local asset not found: {path}")
        stat = path.stat()
        return AssetMetadata(
            uri=uri,
            filename=path.name,
            size_bytes=stat.st_size,
            extension=path.suffix.lower(),
        )

    def materialize(self, uri: str, dest_dir: Path) -> Path:
        _ = dest_dir
        path = validate_local_file_path(uri, self._settings)
        if not path.is_file():
            raise ValidationError(f"Local asset not found: {path}")
        return path
