from __future__ import annotations

import os
from pathlib import Path

import pytest

from agentpost.config import get_settings


def test_default_settings_expand_data_dir_and_timezone(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTPOST_DATA_DIR", str(tmp_path / ".agentpost"))
    monkeypatch.delenv("AGENTPOST_DATABASE_URL", raising=False)
    monkeypatch.delenv("AGENTPOST_TIMEZONE", raising=False)

    s = get_settings()
    assert s.timezone == "America/Bogota"
    assert s.host == "127.0.0.1"
    assert s.port == 8765
    assert s.youtube_daily_quota == 10000
    assert s.credentials_dir == (tmp_path / ".agentpost" / "credentials")
    assert s.profiles_dir == (tmp_path / ".agentpost" / "profiles")
    assert str(tmp_path / ".agentpost" / "agentpost.db") in s.database_url


def test_invalid_timezone_raises_validation_error(monkeypatch):
    monkeypatch.setenv("AGENTPOST_TIMEZONE", "Mars/Olympus")
    with pytest.raises(ValueError, match="Invalid IANA timezone"):
        get_settings()


def test_ensure_dirs_creates_data_credentials_and_profiles(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTPOST_DATA_DIR", str(tmp_path / "ap_data"))
    s = get_settings()
    s.ensure_dirs()

    assert s.data_dir.is_dir()
    assert s.credentials_dir.is_dir()
    assert s.profiles_dir.is_dir()
    if os.name == "posix":
        mode = s.credentials_dir.stat().st_mode & 0o777
        assert mode == 0o700


def test_database_url_expands_tilde(monkeypatch):
    monkeypatch.setenv("AGENTPOST_DATABASE_URL", "sqlite:///~/.agentpost/custom.db")
    s = get_settings()
    assert "~" not in s.database_url
    assert str(Path.home()) in s.database_url
