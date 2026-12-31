from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from agentpost.config import Settings
from agentpost.core.errors import ValidationError
from agentpost.sources.base import AssetMetadata

_GDRIVE_FILE_RE = re.compile(r"/file/d/([A-Za-z0-9_-]+)")
_GDRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,}$")

DRIVE_READONLY_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]


def extract_gdrive_file_id(uri: str) -> str:
    """Extract a Google Drive file ID from gdrive://<id> or drive.google.com URLs."""
    text = uri.strip()
    if text.startswith("gdrive://"):
        file_id = text[len("gdrive://") :].strip().split("/")[0]
        if _GDRIVE_ID_RE.match(file_id):
            return file_id
        raise ValidationError(f"Invalid gdrive:// URI: {uri!r}")

    parsed = urlparse(text)
    if parsed.netloc in {"drive.google.com", "www.drive.google.com"}:
        match = _GDRIVE_FILE_RE.search(parsed.path)
        if match:
            return match.group(1)
        qs = parse_qs(parsed.query)
        if "id" in qs and qs["id"] and _GDRIVE_ID_RE.match(qs["id"][0]):
            return qs["id"][0]

    raise ValidationError(f"Unsupported Google Drive URI: {uri!r}")


class DriveClientProtocol(Protocol):
    def get_metadata(self, file_id: str) -> AssetMetadata: ...

    def download_to_path(self, file_id: str, dest: Path) -> Path: ...


class _GoogleApiDriveClient:
    """Concrete Google Drive API v3 client using OAuth token or Service Account JSON."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._service: Any | None = None

    def _get_service(self) -> Any:
        if self._service is not None:
            return self._service

        from google.auth.transport.requests import Request
        from google.oauth2 import service_account
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        token_path = self._settings.credentials_dir / "gdrive_token.json"
        sa_path = self._settings.credentials_dir / "gdrive_service_account.json"
        creds: Any = None

        if token_path.is_file():
            creds = Credentials.from_authorized_user_file(str(token_path), DRIVE_READONLY_SCOPES)
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
                token_path.write_text(creds.to_json(), encoding="utf-8")
        elif sa_path.is_file():
            raw = json.loads(sa_path.read_text(encoding="utf-8"))
            creds = service_account.Credentials.from_service_account_info(
                raw, scopes=DRIVE_READONLY_SCOPES
            )
        elif (
            self._settings.gdrive_credentials_file
            and self._settings.gdrive_credentials_file.is_file()
        ):
            raw = json.loads(self._settings.gdrive_credentials_file.read_text(encoding="utf-8"))
            if raw.get("type") == "service_account":
                creds = service_account.Credentials.from_service_account_info(
                    raw, scopes=DRIVE_READONLY_SCOPES
                )
            else:
                creds = Credentials.from_authorized_user_info(raw, DRIVE_READONLY_SCOPES)

        if creds is None:
            raise ValidationError(
                "Google Drive credentials not configured. Run `agentpost auth drive` "
                "or set AGENTPOST_GDRIVE_CREDENTIALS_FILE."
            )

        self._service = build("drive", "v3", credentials=creds, cache_discovery=False)
        return self._service

    def get_metadata(self, file_id: str) -> AssetMetadata:
        service = self._get_service()
        meta = (
            service.files()
            .get(fileId=file_id, fields="id,name,size", supportsAllDrives=True)
            .execute()
        )
        name = str(meta.get("name") or f"{file_id}.bin")
        size = int(meta.get("size") or 0)
        return AssetMetadata(
            uri=f"gdrive://{file_id}",
            filename=name,
            size_bytes=size,
            extension=Path(name).suffix.lower(),
        )

    def download_to_path(self, file_id: str, dest: Path) -> Path:
        from googleapiclient.http import MediaIoBaseDownload

        service = self._get_service()
        request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
        with dest.open("wb") as handle:
            downloader = MediaIoBaseDownload(handle, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()
        return dest


class GoogleDriveSource:
    """AssetSource for Google Drive files with ephemeral download into temp dir."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client_factory: Callable[[], DriveClientProtocol] | None = None,
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory
        self._client: DriveClientProtocol | None = None

    def _get_client(self) -> DriveClientProtocol:
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            elif self._settings is not None:
                self._client = _GoogleApiDriveClient(self._settings)
            else:
                raise ValidationError("GoogleDriveSource requires settings or client_factory")
        return self._client

    def supports(self, uri: str) -> bool:
        text = (uri or "").strip()
        return text.startswith("gdrive://") or "drive.google.com" in text

    def validate(self, uri: str) -> AssetMetadata:
        file_id = extract_gdrive_file_id(uri)
        return self._get_client().get_metadata(file_id)

    def materialize(self, uri: str, dest_dir: Path) -> Path:
        file_id = extract_gdrive_file_id(uri)
        client = self._get_client()
        meta = client.get_metadata(file_id)
        safe_name = Path(meta.filename).name or f"{file_id}.bin"
        dest_path = dest_dir / f"{file_id}_{safe_name}"
        return client.download_to_path(file_id, dest_path)
