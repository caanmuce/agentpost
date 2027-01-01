#!/usr/bin/env python3
"""Build the AgentPost PyInstaller --onefile sidecar binary for Tauri v2 externalBin."""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

HIDDEN_IMPORTS: tuple[str, ...] = (
    # Dynamic uvicorn modules
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    # SQLAlchemy + Alembic
    "sqlalchemy.dialects.sqlite",
    "alembic",
    "alembic.runtime.migration",
    # MCP + Google APIs + AgentPost
    "mcp.server.mcpserver",
    "googleapiclient.discovery",
    "google_auth_oauthlib.flow",
    "agentpost.cli",
    "agentpost.mcp_server",
    "agentpost.web.app",
    "agentpost.web.auth",
    "agentpost.web.jobs",
    "agentpost.web.oauth_local",
    "agentpost.adapters.youtube_api",
    "agentpost.adapters.youtube_pw",
    "agentpost.adapters.tiktok_api",
    "agentpost.adapters.tiktok_pw",
    "agentpost.sources.local",
    "agentpost.sources.gdrive",
    "agentpost.db.migrations.env",
)


def detect_rust_target_triple() -> str:
    """Detect the Rust host target triple via `rustc -vV`, with OS/arch fallback."""
    try:
        proc = subprocess.run(
            ["rustc", "-vV"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if line.startswith("host:"):
                    triple = line.split(":", 1)[1].strip()
                    if triple:
                        return triple
    except OSError:
        pass

    machine = platform.machine().lower()
    if sys.platform == "win32":
        return "x86_64-pc-windows-msvc"
    if sys.platform == "darwin":
        arch = "aarch64" if machine in {"arm64", "aarch64"} else "x86_64"
        return f"{arch}-apple-darwin"
    arch = "aarch64" if machine in {"arm64", "aarch64"} else "x86_64"
    return f"{arch}-unknown-linux-gnu"


def build_pyinstaller_args(
    *,
    repo_root: Path,
    target_triple: str,
    output_dir: Path,
) -> list[str]:
    """Build deterministic PyInstaller CLI arguments for agentpost-sidecar."""
    sep = ";" if os.name == "nt" else ":"
    binary_name = f"agentpost-sidecar-{target_triple}"
    entry_script = repo_root / "src" / "agentpost" / "desktop_entry.py"
    templates_dir = repo_root / "src" / "agentpost" / "web" / "templates"
    static_dir = repo_root / "src" / "agentpost" / "web" / "static"
    migrations_dir = repo_root / "src" / "agentpost" / "db" / "migrations"
    alembic_ini = repo_root / "alembic.ini"

    args = [
        "--onefile",
        "--noconfirm",
        "--clean",
        "--console",
        "--name",
        binary_name,
        "--distpath",
        str(output_dir),
        "--workpath",
        str(repo_root / "build" / "pyinstaller"),
        "--specpath",
        str(repo_root / "build" / "pyinstaller"),
        "--paths",
        str(repo_root / "src"),
        "--collect-data",
        "playwright",
        "--collect-data",
        "tzdata",
        "--collect-data",
        "certifi",
        "--add-data",
        f"{templates_dir}{sep}agentpost/web/templates",
        "--add-data",
        f"{migrations_dir}{sep}agentpost/db/migrations",
        "--add-data",
        f"{alembic_ini}{sep}.",
    ]
    if static_dir.is_dir():
        args.extend(["--add-data", f"{static_dir}{sep}agentpost/web/static"])
    for license_doc in ("LICENSE", "LICENSE-NOTICE.md"):
        doc_path = repo_root / license_doc
        if doc_path.exists():
            args.extend(["--add-data", f"{doc_path}{sep}."])
    for hidden in HIDDEN_IMPORTS:
        args.extend(["--hidden-import", hidden])
    args.append(str(entry_script))
    return args


def main() -> int:
    parser = argparse.ArgumentParser(description="Build AgentPost PyInstaller sidecar for Tauri.")
    parser.add_argument("--target", default=None, help="Explicit Rust target triple override")
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Destination directory (default: desktop/src-tauri/binaries)",
    )
    parsed = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    triple = parsed.target or detect_rust_target_triple()
    out_dir = (
        Path(parsed.output_dir)
        if parsed.output_dir
        else repo_root / "desktop" / "src-tauri" / "binaries"
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    args = build_pyinstaller_args(
        repo_root=repo_root,
        target_triple=triple,
        output_dir=out_dir,
    )
    cmd = [sys.executable, "-m", "PyInstaller", *args]
    print(f"Building sidecar for target triple: {triple}")
    started = time.monotonic()
    res = subprocess.run(cmd, cwd=str(repo_root), check=False)
    elapsed = time.monotonic() - started
    if res.returncode != 0:
        return res.returncode

    suffix = ".exe" if "windows" in triple else ""
    built_path = out_dir / f"agentpost-sidecar-{triple}{suffix}"
    if built_path.is_file():
        size_mb = built_path.stat().st_size / (1024 * 1024)
        print(f"Built {built_path} ({size_mb:.1f} MB) in {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
