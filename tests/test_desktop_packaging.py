from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import inspect

from agentpost.db.engine import create_db_engine, run_migrations
from agentpost.desktop_entry import main as desktop_entry_main
from agentpost.mcp_server import configure_stdio_logging


def _load_build_sidecar():
    script_path = Path(__file__).resolve().parent.parent / "packaging" / "build_sidecar.py"
    spec = importlib.util.spec_from_file_location("build_sidecar", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_run_migrations_uses_explicit_script_location_on_clean_db(tmp_path):
    db_path = tmp_path / "fresh_desktop.db"
    url = f"sqlite:///{db_path.as_posix()}"

    run_migrations(url)
    # Idempotent second call
    run_migrations(url)

    engine = create_db_engine(url)
    tables = set(inspect(engine).get_table_names())
    assert {"channels", "publications", "upload_runs", "quota_ledger", "settings"} <= tables


def test_desktop_entry_calls_freeze_support_and_dispatches_cli(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr("multiprocessing.freeze_support", lambda: calls.append("freeze_support"))
    monkeypatch.setattr("agentpost.cli.app", lambda: calls.append("cli_app"))

    desktop_entry_main()
    assert calls == ["freeze_support", "cli_app"]


def test_build_pyinstaller_args_bundles_templates_migrations_playwright_tzdata_certifi():
    mod = _load_build_sidecar()
    repo_root = Path(__file__).resolve().parent.parent
    args = mod.build_pyinstaller_args(
        repo_root=repo_root,
        target_triple="x86_64-pc-windows-msvc",
        output_dir=repo_root / "desktop" / "src-tauri" / "binaries",
    )

    assert "--onefile" in args
    assert "--console" in args
    assert "agentpost-sidecar-x86_64-pc-windows-msvc" in args

    joined = " ".join(args)
    assert "--collect-data playwright" in joined
    assert "--collect-data tzdata" in joined
    assert "--collect-data certifi" in joined
    assert "uvicorn.logging" in joined
    assert "uvicorn.loops.auto" in joined
    assert "uvicorn.protocols.http.auto" in joined
    assert "uvicorn.lifespan.on" in joined
    assert "alembic.ini" in joined
    assert "migrations" in joined
    assert "templates" in joined


def test_detect_rust_target_triple_parses_rustc_vv(monkeypatch):
    mod = _load_build_sidecar()
    fake_output = (
        "rustc 1.85.0 (abc123 2026-01-01)\n"
        "binary: rustc\n"
        "host: aarch64-apple-darwin\n"
        "release: 1.85.0\n"
    )
    monkeypatch.setattr(
        "subprocess.run",
        lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout=fake_output),
    )
    assert mod.detect_rust_target_triple() == "aarch64-apple-darwin"


def test_configure_stdio_logging_reconfigures_utf8_streams(monkeypatch):
    reconfigured: list[tuple[str, str]] = []

    class _FakeStream:
        def __init__(self, name: str):
            self._name = name

        def reconfigure(self, *, encoding: str, errors: str = "strict"):
            reconfigured.append((self._name, encoding))

        def write(self, _s: str) -> int:
            return 0

        def flush(self) -> None:
            pass

    import logging
    import warnings

    root = logging.getLogger()
    orig_handlers = list(root.handlers)
    orig_level = root.level
    orig_showwarning = warnings.showwarning
    try:
        monkeypatch.setattr("sys.stdout", _FakeStream("stdout"))
        monkeypatch.setattr("sys.stderr", _FakeStream("stderr"))
        configure_stdio_logging()
        assert ("stdout", "utf-8") in reconfigured
        assert ("stderr", "utf-8") in reconfigured
    finally:
        root.handlers[:] = orig_handlers
        root.setLevel(orig_level)
        warnings.showwarning = orig_showwarning
        logging.captureWarnings(False)


def test_tauri_conf_loads_existing_splash_html():
    import json

    repo_root = Path(__file__).resolve().parent.parent
    conf_path = repo_root / "desktop" / "src-tauri" / "tauri.conf.json"
    conf = json.loads(conf_path.read_text(encoding="utf-8"))
    window = conf["app"]["windows"][0]
    assert window.get("url") == "splash.html"
    frontend_dist = (conf_path.parent / conf["build"]["frontendDist"]).resolve()
    assert (frontend_dist / window["url"]).is_file()

