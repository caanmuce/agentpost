from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, inspect
from sqlalchemy.orm import Session, sessionmaker

from agentpost.db.models import Base


def expand_sqlite_url(database_url: str) -> str:
    """Expand leading '~' in sqlite:/// URLs and ensure parent directories exist."""
    prefix = "sqlite:///"
    if database_url.startswith(prefix):
        raw_path = database_url[len(prefix) :]
        if raw_path and raw_path != ":memory:":
            expanded = Path(raw_path).expanduser()
            expanded.parent.mkdir(parents=True, exist_ok=True)
            return f"{prefix}{expanded.as_posix()}"
    return database_url


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy 2.0 Engine with SQLite WAL, foreign keys, and busy_timeout."""
    database_url = expand_sqlite_url(database_url)
    connect_args: dict[str, Any] = {}
    is_sqlite = database_url.startswith("sqlite")
    if is_sqlite:
        connect_args["check_same_thread"] = False

    engine = create_engine(database_url, future=True, connect_args=connect_args)

    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA busy_timeout=5000")
            finally:
                cursor.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Return a configured sessionmaker bound to the given engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def init_db(engine: Engine) -> None:
    """Create all ORM tables if they do not exist."""
    Base.metadata.create_all(bind=engine)


def run_migrations(database_url: str) -> None:
    """Run Alembic migrations to head using explicit frozen-safe resource paths."""
    from alembic import command
    from alembic.config import Config

    from agentpost.resources import get_alembic_ini_path, get_migrations_dir

    resolved_url = expand_sqlite_url(database_url)

    # Auto-stamp databases previously initialized via init_db() without alembic_version
    probe_engine = create_db_engine(resolved_url)
    try:
        existing_tables = set(inspect(probe_engine).get_table_names())
    finally:
        probe_engine.dispose()

    ini_path = get_alembic_ini_path()
    migrations_dir = get_migrations_dir()
    cfg = Config(str(ini_path)) if ini_path.is_file() else Config()
    cfg.attributes["explicit_url"] = True
    cfg.set_main_option("script_location", str(migrations_dir))
    cfg.set_main_option("sqlalchemy.url", resolved_url.replace("%", "%%"))

    if "channels" in existing_tables and "alembic_version" not in existing_tables:
        command.stamp(cfg, "0001_initial")
    command.upgrade(cfg, "head")
