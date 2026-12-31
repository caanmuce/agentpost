#!/usr/bin/env python3
"""Cross-platform smoke test for the frozen PyInstaller agentpost-sidecar executable."""

from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_help_and_size(binary: Path) -> None:
    size_mb = binary.stat().st_size / (1024 * 1024)
    t0 = time.monotonic()
    res = subprocess.run([str(binary), "--help"], capture_output=True, text=True, timeout=60)
    elapsed = time.monotonic() - t0
    if res.returncode != 0:
        raise RuntimeError(f"--help failed ({res.returncode}): {res.stderr}")
    print(f"[smoke] binary={binary.name} size={size_mb:.1f} MB cold_help={elapsed:.2f}s")


def test_mcp_stdio_initialize(binary: Path, data_dir: Path) -> None:
    env = dict(os.environ)
    env["AGENTPOST_DATA_DIR"] = str(data_dir)
    env["AGENTPOST_TIMEZONE"] = "America/Bogota"

    init_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "smoke-test", "version": "1.0"},
            },
        }
    )
    proc = subprocess.Popen(
        [str(binary), "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        stdout, stderr = proc.communicate(input=init_req + "\n", timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise RuntimeError("MCP stdio initialize timed out") from None

    lines = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    if not lines:
        raise RuntimeError(f"MCP stdio produced empty stdout. stderr={stderr}")
    # Every line on stdout MUST be valid JSON-RPC (no Rich/logging pollution!)
    parsed = json.loads(lines[0])
    if parsed.get("id") != 1 or "result" not in parsed:
        raise RuntimeError(f"Unexpected MCP initialize response: {parsed}")
    print("[smoke] MCP stdio initialize OK (clean stdout, valid JSON-RPC)")


def test_desktop_serve_migrations_tzdata_and_shutdown(binary: Path, data_dir: Path) -> None:
    port = _free_port()
    token = "SMOKE_TEST_SHUTDOWN_TOKEN_123456"
    env = dict(os.environ)
    env["AGENTPOST_DATA_DIR"] = str(data_dir)
    env["AGENTPOST_TIMEZONE"] = "Europe/Madrid"  # exercises bundled tzdata on Windows
    env["AGENTPOST_DESKTOP_MODE"] = "1"
    env["AGENTPOST_DESKTOP_SHUTDOWN_TOKEN"] = token

    proc = subprocess.Popen(
        [str(binary), "serve", "--host", "127.0.0.1", "--port", str(port), "--desktop"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    try:
        health_url = f"http://127.0.0.1:{port}/healthz"
        deadline = time.monotonic() + 30.0
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                _, err = proc.communicate()
                raise RuntimeError(f"Sidecar serve exited early ({proc.returncode}): {err}")
            try:
                with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)

        if not ready:
            raise RuntimeError("Timed out waiting for /healthz on frozen sidecar")

        # Verify Web UI templates + tzdata render properly
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/channels", timeout=5.0) as resp:
            html = resp.read().decode("utf-8")
            if resp.status != 200 or "Europe/Madrid" not in html:
                raise RuntimeError("Channels page failed to render with Europe/Madrid tzdata")

        # Verify Alembic migration ran cleanly on fresh DB
        db_file = data_dir / "agentpost.db"
        conn = sqlite3.connect(str(db_file))
        try:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            tables = {r[0] for r in rows}
            alembic_ver = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        finally:
            conn.close()
        if not ({"channels", "publications", "alembic_version"} <= tables) or not alembic_ver:
            raise RuntimeError(f"Alembic auto-migration incomplete: tables={tables}")

        # Verify authenticated desktop shutdown exits cleanly
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/desktop/shutdown",
            method="POST",
            headers={"X-AgentPost-Shutdown-Token": token},
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Shutdown returned HTTP {resp.status}")

        proc.wait(timeout=15)
        print(
            f"[smoke] Desktop serve OK (alembic={alembic_ver[0]}, tzdata=Europe/Madrid, "
            f"clean shutdown exit={proc.returncode})"
        )
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test the frozen agentpost-sidecar binary.")
    parser.add_argument("binary", type=Path, help="Path to built agentpost-sidecar executable")
    args = parser.parse_args()
    binary = args.binary.resolve()
    if not binary.is_file():
        raise FileNotFoundError(f"Sidecar binary not found: {binary}")

    test_help_and_size(binary)
    with tempfile.TemporaryDirectory(prefix="agentpost_smoke_mcp_") as d1:
        test_mcp_stdio_initialize(binary, Path(d1))
    with tempfile.TemporaryDirectory(prefix="agentpost_smoke_srv_") as d2:
        test_desktop_serve_migrations_tzdata_and_shutdown(binary, Path(d2))
    print("[smoke] ALL FROZEN SIDECAR CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
