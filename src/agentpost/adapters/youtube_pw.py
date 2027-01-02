from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from agentpost.adapters.base import PublishResult, StepCallback
from agentpost.config import Settings
from agentpost.core.errors import ValidationError
from agentpost.core.validation import ensure_aware_utc, validate_publication_metadata
from agentpost.db.models import (
    STEP_CAPTIONS_UPLOADED,
    STEP_METADATA_UPDATED,
    STEP_THUMBNAIL_SET,
    STEP_VIDEO_UPLOADED,
)
from agentpost.sources.base import ResolvedAssets

YOUTUBE_STUDIO_URL = "https://studio.youtube.com"
TIKTOK_STUDIO_URL = "https://www.tiktok.com/tiktokstudio/upload"

# Isolated YouTube Studio DOM selectors so UI changes are easy to patch in one place.
YOUTUBE_SELECTORS: dict[str, str] = {
    "create_button": "ytcp-button#create-icon, button[aria-label='Create']",
    "upload_menu_item": "tp-yt-paper-item#text-item-0",
    "file_input": "input[type='file'][name='Filedata'], input[type='file']",
    "title_input": "ytcp-social-suggestions-textbox#title-textarea div#textbox",
    "description_input": "ytcp-social-suggestions-textbox#description-textarea div#textbox",
    "thumbnail_input": "input#file-loader[type='file']",
    "made_for_kids_no": "tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_NOT_MFK']",
    "made_for_kids_yes": "tp-yt-paper-radio-button[name='VIDEO_MADE_FOR_KIDS_MFK']",
    "next_button": "ytcp-button#next-button",
    "subtitle_file_input": "input[type='file'][accept*='.srt']",
    "schedule_radio": "tp-yt-paper-radio-button#schedule-radio-button",
    "date_input": "ytcp-date-picker input",
    "time_input": "ytcp-form-input-container#time-of-day-container input",
    "done_button": "ytcp-button#done-button",
    "video_url_link": "a.style-scope.ytcp-video-info[href*='youtu.be']",
}

_YT_ID_RE = re.compile(r"(?:youtu\.be/|watch\?v=|shorts/)([A-Za-z0-9_-]{4,})")


@dataclass(frozen=True)
class BrowserReadiness:
    available: bool
    channel: str | None
    source: str
    message: str


def _import_sync_playwright() -> Any:
    from playwright.sync_api import sync_playwright

    return sync_playwright


def is_playwright_sdk_installed() -> bool:
    try:
        _import_sync_playwright()
        return True
    except ImportError:
        return False


def get_sync_playwright() -> Any:
    try:
        return _import_sync_playwright()
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Install the optional desktop extra with:\n"
            '  pip install "agentpost[playwright]"\n'
            "  playwright install chromium"
        ) from exc


def _playwright_browsers_dir() -> Path:
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if custom and custom != "0":
        return Path(custom).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app) / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def _has_managed_chromium() -> bool:
    root = _playwright_browsers_dir()
    if not root.is_dir():
        return False
    return any(p.name.startswith("chromium") and p.is_dir() for p in root.iterdir())


def _find_system_browser_channel() -> str | None:
    if sys.platform == "darwin":
        if Path("/Applications/Google Chrome.app").exists():
            return "chrome"
        if Path("/Applications/Microsoft Edge.app").exists():
            return "msedge"
        return None
    if os.name == "nt":
        program_files = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        for base in program_files:
            if not base:
                continue
            if (Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe").is_file():
                return "chrome"
        for base in program_files:
            if not base:
                continue
            if (Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe").is_file():
                return "msedge"
        return None
    for binary in ("google-chrome", "google-chrome-stable"):
        if shutil.which(binary):
            return "chrome"
    for binary in ("microsoft-edge", "microsoft-edge-stable"):
        if shutil.which(binary):
            return "msedge"
    return None


def detect_playwright_browser_channel() -> BrowserReadiness:
    """Detect managed Playwright Chromium or fall back to system Chrome / Edge."""
    if _has_managed_chromium():
        return BrowserReadiness(
            available=True,
            channel=None,
            source="playwright_chromium",
            message="Playwright Chromium is installed and ready.",
        )
    channel = _find_system_browser_channel()
    if channel == "chrome":
        return BrowserReadiness(
            available=True,
            channel="chrome",
            source="system_chrome",
            message="Using system Google Chrome for Playwright Studio automation.",
        )
    if channel == "msedge":
        return BrowserReadiness(
            available=True,
            channel="msedge",
            source="system_msedge",
            message="Using system Microsoft Edge for Playwright Studio automation.",
        )
    return BrowserReadiness(
        available=False,
        channel=None,
        source="missing",
        message="No Chromium, Chrome, or Edge browser found. Click Download Chromium to install.",
    )


def _get_playwright_driver_cmd() -> tuple[list[str], dict[str, str]]:
    """Return Playwright's internal Node driver command + env (works inside frozen bundles)."""
    from playwright._impl._driver import compute_driver_executable, get_driver_env

    computed = compute_driver_executable()
    cmd = (
        [str(part) for part in computed]
        if isinstance(computed, (list, tuple))
        else [str(computed)]
    )
    env = dict(os.environ)
    env.update(get_driver_env())
    return cmd, env


def install_playwright_chromium(*, cancel_event: threading.Event | None = None) -> str:
    """Install Playwright's Chromium browser via Playwright's internal Node driver."""
    driver_cmd, env = _get_playwright_driver_cmd()
    proc = subprocess.Popen(
        [*driver_cmd, "install", "chromium"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    while proc.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            proc.terminate()
            return "Chromium installation canceled."
        time.sleep(0.2)
    _, stderr = proc.communicate()
    if proc.returncode != 0:
        detail = stderr.strip() or proc.returncode
        raise RuntimeError(f"Playwright Chromium install failed: {detail}")
    return "Playwright Chromium installed successfully."


def launch_persistent_studio_context(
    pw: Any,
    profile_dir: Path,
    *,
    headless: bool,
) -> Any:
    """Launch a persistent Chromium context, reusing system Chrome/Edge when needed."""
    readiness = detect_playwright_browser_channel()
    kwargs: dict[str, Any] = {"headless": headless}
    if readiness.channel:
        kwargs["channel"] = readiness.channel
    return pw.chromium.launch_persistent_context(str(profile_dir), **kwargs)


def open_login_session(
    platform: str,
    profile_dir: Path,
    *,
    playwright_factory: Callable[[], Any] | None = None,
) -> None:
    """Open a persistent Chromium browser window (CLI mode: waits for Enter in terminal)."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    factory = playwright_factory or get_sync_playwright()
    target_url = YOUTUBE_STUDIO_URL if platform == "youtube" else TIKTOK_STUDIO_URL
    with factory() as pw:
        context = launch_persistent_studio_context(pw, profile_dir, headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(target_url, wait_until="domcontentloaded")
            input(
                f"Complete login in the opened Chromium window for {platform}, "
                "then press Enter here to save the profile..."
            )
        finally:
            context.close()


def open_gui_login_session(
    platform: str,
    profile_dir: Path,
    *,
    cancel_event: threading.Event | None = None,
    playwright_factory: Callable[[], Any] | None = None,
) -> str:
    """Open a visible browser for Desktop/Web UI login and wait until window close or cancel."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    factory = playwright_factory or get_sync_playwright()
    target_url = YOUTUBE_STUDIO_URL if platform == "youtube" else TIKTOK_STUDIO_URL
    with factory() as pw:
        context = launch_persistent_studio_context(pw, profile_dir, headless=False)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(target_url, wait_until="domcontentloaded")
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    return "Browser login canceled."
                if not context.pages:
                    break
                if hasattr(page, "is_closed") and page.is_closed():
                    break
                time.sleep(0.25)
        finally:
            context.close()
    return f"Saved browser profile for {platform}."


class YouTubeStudioPlaywrightAdapter:
    """Day-1 local browser adapter automating YouTube Studio with a persistent profile."""

    name = "youtube_studio_pw"
    supports_native_schedule = True
    max_schedule_ahead_days: int | None = None

    def __init__(
        self,
        settings: Settings,
        *,
        playwright_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._settings = settings
        self._playwright_factory = playwright_factory

    def validate_publication(self, pub: Any) -> list[str]:
        errors = validate_publication_metadata(pub)
        if pub.content_type not in {"youtube_long", "youtube_short"}:
            errors.append(
                f"YouTubeStudioPlaywrightAdapter does not support content_type {pub.content_type!r}"
            )
        return errors

    def estimate_quota_cost(self, pub: Any) -> int:
        _ = pub
        return 0

    def publish(
        self,
        pub: Any,
        assets: ResolvedAssets,
        *,
        dry_run: bool = False,
        on_step_complete: StepCallback | None = None,
    ) -> PublishResult:
        errors = self.validate_publication(pub)
        if errors:
            raise ValidationError("; ".join(errors), details=errors)

        now = datetime.now(UTC)
        scheduled_utc = ensure_aware_utc(pub.scheduled_at)
        is_future = scheduled_utc > now
        target_status: str = "scheduled_remote" if is_future else "published"

        if dry_run:
            return PublishResult(
                status=target_status,  # type: ignore[arg-type]
                remote_video_id=getattr(pub, "remote_video_id", None) or "dry-run-yt-pw",
                remote_url="https://studio.youtube.com",
                steps_completed=list(getattr(pub, "steps_completed", None) or []),
                quota_cost=0,
            )

        from agentpost.config import resolve_under_dir

        profile_dir = resolve_under_dir(
            self._settings.profiles_dir, pub.channel.slug, label="channel slug"
        )
        profile_dir.mkdir(parents=True, exist_ok=True)
        factory = self._playwright_factory or get_sync_playwright()
        steps: list[str] = list(getattr(pub, "steps_completed", None) or [])

        with factory() as pw:
            context = launch_persistent_studio_context(
                pw, profile_dir, headless=self._settings.playwright_headless
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(YOUTUBE_STUDIO_URL, wait_until="domcontentloaded")
                page.locator(YOUTUBE_SELECTORS["create_button"]).first.click()
                page.locator(YOUTUBE_SELECTORS["upload_menu_item"]).first.click()
                page.locator(YOUTUBE_SELECTORS["file_input"]).first.set_input_files(
                    str(assets.video_path)
                )

                raw_url = (
                    page.locator(YOUTUBE_SELECTORS["video_url_link"]).first.text_content() or ""
                ).strip()
                match = _YT_ID_RE.search(raw_url)
                video_id = match.group(1) if match else f"yt_pw_{pub.id}"
                remote_url = raw_url if raw_url.startswith("http") else f"https://youtu.be/{video_id}"

                if STEP_VIDEO_UPLOADED not in steps:
                    steps.append(STEP_VIDEO_UPLOADED)
                    if on_step_complete is not None:
                        on_step_complete(STEP_VIDEO_UPLOADED, video_id, remote_url)

                page.locator(YOUTUBE_SELECTORS["title_input"]).first.fill(pub.title)
                page.locator(YOUTUBE_SELECTORS["description_input"]).first.fill(
                    pub.description or ""
                )
                kids_sel = (
                    YOUTUBE_SELECTORS["made_for_kids_yes"]
                    if getattr(pub, "made_for_kids", False)
                    else YOUTUBE_SELECTORS["made_for_kids_no"]
                )
                page.locator(kids_sel).first.click()
                if STEP_METADATA_UPDATED not in steps:
                    steps.append(STEP_METADATA_UPDATED)
                    if on_step_complete is not None:
                        on_step_complete(STEP_METADATA_UPDATED, video_id, remote_url)

                if assets.thumbnail_path is not None and STEP_THUMBNAIL_SET not in steps:
                    page.locator(YOUTUBE_SELECTORS["thumbnail_input"]).first.set_input_files(
                        str(assets.thumbnail_path)
                    )
                    steps.append(STEP_THUMBNAIL_SET)
                    if on_step_complete is not None:
                        on_step_complete(STEP_THUMBNAIL_SET, video_id, remote_url)

                # Advance wizard: Details -> Video Elements -> Checks -> Visibility
                page.locator(YOUTUBE_SELECTORS["next_button"]).first.click()
                if assets.subtitles and STEP_CAPTIONS_UPLOADED not in steps:
                    for sub in assets.subtitles:
                        page.locator(YOUTUBE_SELECTORS["subtitle_file_input"]).first.set_input_files(
                            str(sub.path)
                        )
                    steps.append(STEP_CAPTIONS_UPLOADED)
                    if on_step_complete is not None:
                        on_step_complete(STEP_CAPTIONS_UPLOADED, video_id, remote_url)

                page.locator(YOUTUBE_SELECTORS["next_button"]).first.click()
                page.locator(YOUTUBE_SELECTORS["next_button"]).first.click()

                if is_future:
                    local_dt = scheduled_utc.astimezone(ZoneInfo(pub.timezone))
                    page.locator(YOUTUBE_SELECTORS["schedule_radio"]).first.click()
                    page.locator(YOUTUBE_SELECTORS["date_input"]).first.fill(
                        local_dt.strftime("%Y-%m-%d")
                    )
                    page.locator(YOUTUBE_SELECTORS["time_input"]).first.fill(
                        local_dt.strftime("%H:%M")
                    )

                page.locator(YOUTUBE_SELECTORS["done_button"]).first.click()
                page.wait_for_timeout(1000)
            finally:
                context.close()

        return PublishResult(
            status=target_status,  # type: ignore[arg-type]
            remote_video_id=video_id,
            remote_url=remote_url,
            steps_completed=steps,
            quota_cost=0,
        )
