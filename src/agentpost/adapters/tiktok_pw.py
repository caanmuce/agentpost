from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from agentpost.adapters.base import PublishResult, StepCallback
from agentpost.adapters.youtube_pw import (
    TIKTOK_STUDIO_URL,
    get_sync_playwright,
    launch_persistent_studio_context,
)
from agentpost.config import Settings
from agentpost.core.errors import ValidationError
from agentpost.core.validation import (
    ensure_aware_utc,
    format_tiktok_caption,
    validate_publication_metadata,
)
from agentpost.db.models import STEP_METADATA_UPDATED, STEP_VIDEO_UPLOADED
from agentpost.sources.base import ResolvedAssets

# Isolated TikTok Studio DOM selectors so UI changes are easy to patch in one place.
TIKTOK_SELECTORS: dict[str, str] = {
    "file_input": "input[type='file'][accept*='video'], input[type='file']",
    "caption_editor": (
        "div[contenteditable='true'][role='combobox'], div.public-DraftEditor-content"
    ),
    "schedule_radio": "input[type='radio'][value='schedule'], label:has-text('Schedule')",
    "date_input": "input[aria-label*='Date'], input[placeholder*='Date']",
    "time_input": "input[aria-label*='Time'], input[placeholder*='Time']",
    "post_button": (
        "button[data-e2e='post_video_button'], button:has-text('Schedule'), button:has-text('Post')"
    ),
}


class TikTokStudioPlaywrightAdapter:
    """Day-1 local browser adapter automating TikTok Studio with a persistent profile."""

    name = "tiktok_studio_pw"
    supports_native_schedule = True
    max_schedule_ahead_days: int | None = 10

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
        if pub.content_type != "tiktok":
            errors.append(
                f"TikTokStudioPlaywrightAdapter does not support content_type {pub.content_type!r}"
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
                remote_video_id=getattr(pub, "remote_video_id", None) or "dry-run-tt-pw",
                remote_url=TIKTOK_STUDIO_URL,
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
        caption = format_tiktok_caption(pub.description or "", pub.hashtags or []) or pub.title
        remote_id = getattr(pub, "remote_video_id", None) or f"tt_pw_{pub.id}"
        remote_url = "https://www.tiktok.com/tiktokstudio/content"

        with factory() as pw:
            context = launch_persistent_studio_context(
                pw, profile_dir, headless=self._settings.playwright_headless
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(TIKTOK_STUDIO_URL, wait_until="domcontentloaded")
                page.locator(TIKTOK_SELECTORS["file_input"]).first.set_input_files(
                    str(assets.video_path)
                )
                if STEP_VIDEO_UPLOADED not in steps:
                    steps.append(STEP_VIDEO_UPLOADED)
                    if on_step_complete is not None:
                        on_step_complete(STEP_VIDEO_UPLOADED, remote_id, remote_url)

                page.locator(TIKTOK_SELECTORS["caption_editor"]).first.fill(caption)
                if STEP_METADATA_UPDATED not in steps:
                    steps.append(STEP_METADATA_UPDATED)
                    if on_step_complete is not None:
                        on_step_complete(STEP_METADATA_UPDATED, remote_id, remote_url)

                if is_future:
                    local_dt = scheduled_utc.astimezone(ZoneInfo(pub.timezone))
                    page.locator(TIKTOK_SELECTORS["schedule_radio"]).first.click()
                    page.locator(TIKTOK_SELECTORS["date_input"]).first.fill(
                        local_dt.strftime("%Y-%m-%d")
                    )
                    page.locator(TIKTOK_SELECTORS["time_input"]).first.fill(
                        local_dt.strftime("%H:%M")
                    )

                page.locator(TIKTOK_SELECTORS["post_button"]).first.click()
                page.wait_for_timeout(1000)
            finally:
                context.close()

        return PublishResult(
            status=target_status,  # type: ignore[arg-type]
            remote_video_id=remote_id,
            remote_url=remote_url,
            steps_completed=steps,
            quota_cost=0,
        )
