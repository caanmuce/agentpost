from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from agentpost.db.models import Base


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy 2.0 Engine with SQLite WAL, foreign keys, and busy_timeout."""
    connect_args: dict[str, Any] = {}
    is_sqlite = database_url.startswith("sqlite")
    if is_sqlite:
        connect_args["check_same_thread"] = False
        prefix = "sqlite:///"
        if database_url.startswith(prefix):
            raw_path = database_url[len(prefix) :]
            if raw_path and raw_path != ":memory:":
                Path(raw_path).expanduser().parent.mkdir(parents=True, exist_ok=True)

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

    prefix = "sqlite:///"
    if database_url.startswith(prefix):
        raw_path = database_url[len(prefix) :]
        if raw_path and raw_path != ":memory:":
            Path(raw_path).expanduser().parent.mkdir(parents=True, exist_ok=True)

    ini_path = get_alembic_ini_path()
    migrations_dir = get_migrations_dir()
    cfg = Config(str(ini_path)) if ini_path.is_file() else Config()
    cfg.set_main_option("script_location", str(migrations_dir))
    cfg.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(cfg, "head")
