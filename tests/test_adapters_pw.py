from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from agentpost.adapters.registry import build_default_adapter_registry
from agentpost.adapters.tiktok_pw import TIKTOK_SELECTORS, TikTokStudioPlaywrightAdapter
from agentpost.adapters.youtube_pw import (
    YOUTUBE_SELECTORS,
    YouTubeStudioPlaywrightAdapter,
    open_login_session,
)
from agentpost.config import Settings
from agentpost.sources.base import ResolvedAssets


class _FakeLocator:
    def __init__(self, log: list[tuple], selector: str):
        self._log = log
        self._selector = selector

    @property
    def first(self):
        return self

    def click(self, **_kwargs):
        self._log.append(("click", self._selector))

    def fill(self, value: str, **_kwargs):
        self._log.append(("fill", self._selector, value))

    def set_input_files(self, path: str, **_kwargs):
        self._log.append(("set_input_files", self._selector, path))

    def text_content(self, **_kwargs):
        return "https://youtu.be/PW_SYNTH_1"


class _FakePage:
    def __init__(self, log: list[tuple]):
        self._log = log

    def goto(self, url: str, **_kwargs):
        self._log.append(("goto", url))

    def locator(self, selector: str):
        return _FakeLocator(self._log, selector)

    def wait_for_timeout(self, ms: int):
        self._log.append(("wait", ms))


class _FakeContext:
    def __init__(self, log: list[tuple]):
        self.pages = [_FakePage(log)]

    def new_page(self):
        return self.pages[0]

    def close(self):
        pass


class _FakePlaywrightCM:
    def __init__(self, log: list[tuple]):
        self._log = log

    def __enter__(self):
        log = self._log

        class _Chromium:
            def launch_persistent_context(self, user_data_dir: str, **_kwargs):
                log.append(("launch", user_data_dir))
                return _FakeContext(log)

        return SimpleNamespace(chromium=_Chromium())

    def __exit__(self, *_args):
        return False


def test_playwright_missing_raises_clear_install_hint(tmp_path, monkeypatch):
    def _raise_import():
        raise ImportError("No module named 'playwright'")

    monkeypatch.setattr("agentpost.adapters.youtube_pw._import_sync_playwright", _raise_import)
    with pytest.raises(RuntimeError, match='pip install "agentpost\\[playwright\\]"'):
        open_login_session("youtube", tmp_path / "profile")


def test_youtube_pw_dry_run_and_mocked_page_flow(tmp_path):
    video = tmp_path / "ep.mp4"
    video.write_bytes(b"mp4")
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"jpg")
    assets = ResolvedAssets(video_path=video, thumbnail_path=thumb)

    pub = SimpleNamespace(
        id="pw-1",
        content_type="youtube_long",
        scheduled_at=datetime.now(UTC) + timedelta(days=2),
        timezone="America/Bogota",
        title="PW Synthetic Video",
        description="PW Description",
        tags=[],
        hashtags=[],
        privacy="public",
        synthetic_content=False,
        made_for_kids=False,
        video_source=str(video),
        thumbnail_source=str(thumb),
        subtitles=[],
        remote_video_id=None,
        remote_url=None,
        steps_completed=[],
        channel=SimpleNamespace(slug="yt-pw", platform="youtube", adapter_mode="playwright"),
    )

    log: list[tuple] = []
    adapter = YouTubeStudioPlaywrightAdapter(
        Settings(data_dir=tmp_path),
        playwright_factory=lambda: _FakePlaywrightCM(log),
    )
    assert adapter.supports_native_schedule is True
    assert adapter.max_schedule_ahead_days is None
    assert "file_input" in YOUTUBE_SELECTORS

    dry = adapter.publish(pub, assets, dry_run=True)
    assert dry.status == "scheduled_remote"
    assert log == []

    live = adapter.publish(pub, assets, dry_run=False)
    assert live.status == "scheduled_remote"
    assert live.remote_video_id == "PW_SYNTH_1"
    assert any(item[0] == "set_input_files" for item in log)


def test_tiktok_pw_declares_10_day_schedule_window_and_mocked_flow(tmp_path):
    video = tmp_path / "short.mp4"
    video.write_bytes(b"mp4")
    assets = ResolvedAssets(video_path=video)

    pub = SimpleNamespace(
        id="tt-pw-1",
        content_type="tiktok",
        scheduled_at=datetime.now(UTC) + timedelta(days=3),
        timezone="America/Bogota",
        title="TT PW Short",
        description="TT caption",
        tags=[],
        hashtags=["#demo"],
        privacy="public",
        video_source=str(video),
        thumbnail_source=None,
        subtitles=[],
        remote_video_id=None,
        remote_url=None,
        steps_completed=[],
        channel=SimpleNamespace(slug="tt-pw", platform="tiktok", adapter_mode="playwright"),
    )

    log: list[tuple] = []
    adapter = TikTokStudioPlaywrightAdapter(
        Settings(data_dir=tmp_path),
        playwright_factory=lambda: _FakePlaywrightCM(log),
    )
    assert adapter.supports_native_schedule is True
    assert adapter.max_schedule_ahead_days == 10
    assert "file_input" in TIKTOK_SELECTORS

    res = adapter.publish(pub, assets, dry_run=False)
    assert res.status == "scheduled_remote"
    assert any(item[0] == "set_input_files" for item in log)


def test_default_registry_includes_playwright_adapters(tmp_path):
    reg = build_default_adapter_registry(Settings(data_dir=tmp_path))
    assert reg.get("youtube", "playwright").name == "youtube_studio_pw"
    assert reg.get("tiktok", "playwright").name == "tiktok_studio_pw"


def test_detect_playwright_browser_falls_back_to_system_chrome_or_edge(monkeypatch):
    from agentpost.adapters.youtube_pw import detect_playwright_browser_channel

    monkeypatch.setattr("agentpost.adapters.youtube_pw._has_managed_chromium", lambda: False)
    monkeypatch.setattr(
        "agentpost.adapters.youtube_pw._find_system_browser_channel",
        lambda: "chrome",
    )
    readiness = detect_playwright_browser_channel()
    assert readiness.available is True
    assert readiness.channel == "chrome"
    assert readiness.source == "system_chrome"


def test_open_gui_login_session_waits_for_browser_close_without_stdin_input(tmp_path, monkeypatch):
    import threading

    from agentpost.adapters.youtube_pw import open_gui_login_session

    def _forbid_input(*_args, **_kwargs):
        raise AssertionError("open_gui_login_session must never call input()")

    monkeypatch.setattr("builtins.input", _forbid_input)
    log: list[tuple] = []
    cancel_event = threading.Event()
    cancel_event.set()  # immediately signals close/cancel so test finishes fast

    open_gui_login_session(
        "youtube",
        tmp_path / "gui_profile",
        cancel_event=cancel_event,
        playwright_factory=lambda: _FakePlaywrightCM(log),
    )
    assert any(entry[0] == "goto" for entry in log)


def test_install_playwright_chromium_uses_internal_driver_not_sys_executable(monkeypatch):
    from agentpost.adapters.youtube_pw import install_playwright_chromium

    captured_cmd: list[list[str]] = []

    class _FakeProc:
        returncode = 0

        def poll(self):
            return 0

        def communicate(self, timeout=None):
            return ("installed", "")

        def terminate(self):
            pass

    monkeypatch.setattr(
        "agentpost.adapters.youtube_pw._get_playwright_driver_cmd",
        lambda: (["/opt/pw/node", "/opt/pw/cli.js"], {"PLAYWRIGHT_NODEJS_PATH": "/opt/pw/node"}),
    )
    monkeypatch.setattr(
        "subprocess.Popen",
        lambda cmd, **kwargs: (captured_cmd.append(list(cmd)), _FakeProc())[1],
    )

    install_playwright_chromium()
    assert captured_cmd == [["/opt/pw/node", "/opt/pw/cli.js", "install", "chromium"]]
