from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def set_secure_file_permissions(path: Path) -> None:
    """Restrict file permissions to owner read/write (0600) on POSIX systems.

    Note: On Windows, POSIX chmod bits are not enforced for NTFS ACLs; users on
    Windows should rely on their OS user-profile directory ACLs.
    """
    if os.name == "posix" and path.exists():
        path.chmod(0o600)


def _expand_sqlite_url(url: str) -> str:
    """Expand '~' inside sqlite:/// URLs while preserving non-SQLite URLs."""
    prefix = "sqlite:///"
    if url.startswith(prefix):
        raw_path = url[len(prefix) :]
        if raw_path and raw_path != ":memory:" and "~" in raw_path:
            expanded = Path(raw_path).expanduser().as_posix()
            return f"{prefix}{expanded}"
    return url


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_prefix="AGENTPOST_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default_factory=lambda: Path("~/.agentpost"))
    database_url: str = ""
    timezone: str = "America/Bogota"
    host: str = "127.0.0.1"
    port: int = 8765
    api_token: str | None = None
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict"] = "lax"
    poll_interval_seconds: int = 60
    stale_upload_timeout_seconds: int = 3600
    youtube_daily_quota: int = 10000
    playwright_headless: bool = False
    gdrive_credentials_file: Path | None = None
    license_key: str | None = None
    license_endpoint: str | None = None
    allowed_media_dirs: list[Path] = Field(default_factory=list)

    @field_validator("data_dir", mode="before")
    @classmethod
    def _expand_data_dir(cls, value: str | Path) -> Path:
        return Path(value).expanduser()

    @field_validator("gdrive_credentials_file", mode="before")
    @classmethod
    def _expand_gdrive_credentials_file(cls, value: str | Path | None) -> Path | None:
        if value is None or value == "":
            return None
        return Path(value).expanduser()

    @field_validator("allowed_media_dirs", mode="before")
    @classmethod
    def _parse_allowed_media_dirs(cls, value: str | list[str | Path] | None) -> list[Path]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            parts = [p.strip() for p in value.split(os.pathsep) if p.strip()]
            return [Path(p).expanduser().resolve() for p in parts]
        return [Path(p).expanduser().resolve() for p in value]

    @field_validator("api_token", "license_key", "license_endpoint", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
            raise ValueError(f"Invalid IANA timezone: {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _resolve_database_url(self) -> Settings:
        if not self.database_url:
            db_path = (self.data_dir / "agentpost.db").expanduser().as_posix()
            self.database_url = f"sqlite:///{db_path}"
        else:
            self.database_url = _expand_sqlite_url(self.database_url)
        return self

    @property
    def credentials_dir(self) -> Path:
        return self.data_dir / "credentials"

    @property
    def profiles_dir(self) -> Path:
        return self.data_dir / "profiles"

    @property
    def zoneinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def ensure_dirs(self) -> None:
        """Create data, credentials, and browser profile directories with safe POSIX modes."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.credentials_dir.mkdir(parents=True, exist_ok=True)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            self.data_dir.chmod(0o700)
            self.credentials_dir.chmod(0o700)
            self.profiles_dir.chmod(0o700)


def resolve_under_dir(root_dir: Path, relative_name: str, *, label: str = "path") -> Path:
    """Resolve a plain filename strictly inside root_dir, blocking traversal and escapes."""
    from agentpost.core.errors import ValidationError

    name = relative_name.strip()
    if (
        not name
        or "/" in name
        or "\\" in name
        or name in {".", ".."}
        or Path(name).is_absolute()
    ):
        raise ValidationError(f"Invalid {label}: {relative_name!r} must be a plain filename")
    root = root_dir.expanduser().resolve()
    target = (root / name).resolve()
    if target == root or not target.is_relative_to(root):
        raise ValidationError(f"Invalid {label}: escapes {root}")
    return target


def get_settings() -> Settings:
    """Return a freshly loaded Settings instance from the current environment."""
    return Settings()
