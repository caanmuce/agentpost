from __future__ import annotations

import sys
from pathlib import Path


def _meipass_root() -> Path | None:
    raw = getattr(sys, "_MEIPASS", None)
    return Path(raw) if raw else None


def get_templates_dir() -> Path:
    """Resolve Jinja2 templates directory for both source/wheel and PyInstaller frozen bundles."""
    meipass = _meipass_root()
    if meipass is not None:
        candidate = meipass / "agentpost" / "web" / "templates"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "web" / "templates"


def get_static_dir() -> Path:
    """Resolve static assets directory for both source/wheel and PyInstaller frozen bundles."""
    meipass = _meipass_root()
    if meipass is not None:
        candidate = meipass / "agentpost" / "web" / "static"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "web" / "static"


def get_migrations_dir() -> Path:
    """Resolve Alembic migrations directory for both source/wheel and PyInstaller bundles."""
    meipass = _meipass_root()
    if meipass is not None:
        candidate = meipass / "agentpost" / "db" / "migrations"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "db" / "migrations"


def get_alembic_ini_path() -> Path:
    """Resolve alembic.ini for both source checkouts and PyInstaller frozen bundles."""
    meipass = _meipass_root()
    if meipass is not None:
        candidate = meipass / "alembic.ini"
        if candidate.is_file():
            return candidate
    # Repo checkout layout: src/agentpost/resources.py -> repo_root/alembic.ini
    return Path(__file__).resolve().parent.parent.parent / "alembic.ini"
