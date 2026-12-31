from __future__ import annotations

import threading
import time

from fastapi.testclient import TestClient

from agentpost.config import Settings
from agentpost.web.app import create_app
from agentpost.web.auth import is_local_gui_allowed
from agentpost.web.jobs import AuthJobRegistry


def test_localhost_middleware_blocks_dns_rebinding_host_and_cross_origin_post(tmp_path):
    settings = Settings(data_dir=tmp_path / "sec_local", api_token=None)
    app = create_app(settings, start_worker=False)

    with TestClient(
        app, base_url="http://127.0.0.1:8765", follow_redirects=False
    ) as client:
        # Rejects Starlette default 'testserver' Host -> proves testserver is NOT allowlisted
        r_testserver = client.get("/", headers={"Host": "testserver"})
        assert r_testserver.status_code == 403

        # DNS rebinding via forged Host header
        r_evil_host = client.get("/", headers={"Host": "evil.example:8765"})
        assert r_evil_host.status_code == 403

        # Cross-origin POST via Origin header
        r_evil_origin = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_origin.status_code == 403

        # Cross-site POST via Sec-Fetch-Site when Origin is absent
        r_sec_fetch = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert r_sec_fetch.status_code == 403

        # Legitimate same-origin POST on loopback succeeds
        r_ok = client.post(
            "/settings/license",
            data={"license_key": ""},
            headers={"Origin": "http://127.0.0.1:8765", "Sec-Fetch-Site": "same-origin"},
        )
        assert r_ok.status_code == 303


def test_desktop_shutdown_endpoint_absent_without_desktop_mode(tmp_path):
    settings = Settings(data_dir=tmp_path / "no_desktop", api_token=None)
    app = create_app(settings, start_worker=False, desktop_mode=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        res = client.post("/api/desktop/shutdown")
        assert res.status_code == 404


def test_desktop_shutdown_endpoint_requires_ephemeral_token(tmp_path):
    triggered = []
    settings = Settings(data_dir=tmp_path / "yes_desktop", api_token=None)
    app = create_app(
        settings,
        start_worker=False,
        desktop_mode=True,
        shutdown_token="EPHEMERAL_SYNTHETIC_TOKEN",
        on_shutdown_request=lambda: triggered.append(True),
    )

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.post("/api/desktop/shutdown").status_code == 401
        assert (
            client.post(
                "/api/desktop/shutdown",
                headers={"X-AgentPost-Shutdown-Token": "wrong"},
            ).status_code
            == 401
        )
        assert triggered == []

        ok = client.post(
            "/api/desktop/shutdown",
            headers={"X-AgentPost-Shutdown-Token": "EPHEMERAL_SYNTHETIC_TOKEN"},
        )
        assert ok.status_code == 200
        assert triggered == [True]


def test_auth_job_registry_runs_outside_event_loop_and_supports_cancel():
    registry = AuthJobRegistry(default_timeout_seconds=10.0)
    started = threading.Event()
    saw_cancel = threading.Event()

    def slow_job(cancel_event: threading.Event) -> str:
        started.set()
        if cancel_event.wait(timeout=5.0):
            saw_cancel.set()
            return "canceled"
        return "done"

    job = registry.start("playwright_login", slow_job)
    assert job.status == "running"
    assert started.wait(timeout=2.0)

    assert registry.cancel(job.id) is True
    assert saw_cancel.wait(timeout=2.0)

    # Give worker thread a moment to settle final state
    for _ in range(20):
        cur = registry.get(job.id)
        if cur and cur.status != "running":
            break
        time.sleep(0.02)

    final = registry.get(job.id)
    assert final is not None
    assert final.status == "canceled"


def test_is_local_gui_allowed_respects_agentpost_mode_and_dockerenv(tmp_path, monkeypatch):
    s_local = Settings(data_dir=tmp_path, host="127.0.0.1")
    monkeypatch.delenv("AGENTPOST_MODE", raising=False)
    assert is_local_gui_allowed(s_local, desktop_mode=False, dockerenv_exists=False) is True
    assert is_local_gui_allowed(s_local, desktop_mode=False, dockerenv_exists=True) is False

    monkeypatch.setenv("AGENTPOST_MODE", "docker")
    assert is_local_gui_allowed(s_local, desktop_mode=False, dockerenv_exists=False) is False

    monkeypatch.setenv("AGENTPOST_MODE", "desktop")
    assert is_local_gui_allowed(s_local, desktop_mode=False, dockerenv_exists=True) is True
