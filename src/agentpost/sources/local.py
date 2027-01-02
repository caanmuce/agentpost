from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlparse

from agentpost.core.errors import ValidationError
from agentpost.sources.base import AssetMetadata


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


class LocalFileSource:
    """AssetSource for local filesystem paths and file:// URIs."""

    def supports(self, uri: str) -> bool:
        if not uri:
            return False
        if uri.startswith(("gdrive://", "http://", "https://")):
            return False
        return True

    def validate(self, uri: str) -> AssetMetadata:
        path = _uri_to_local_path(uri)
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
        path = _uri_to_local_path(uri)
        if not path.is_file():
            raise ValidationError(f"Local asset not found: {path}")
        return path
