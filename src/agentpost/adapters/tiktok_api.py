from __future__ import annotations

from typing import Any

import httpx

from agentpost.adapters.base import PublishResult, StepCallback
from agentpost.adapters.youtube_api import load_json_secret_field
from agentpost.config import Settings
from agentpost.core.errors import (
    AmbiguousUploadError,
    PermanentPlatformError,
    ValidationError,
)
from agentpost.core.validation import format_tiktok_caption, validate_publication_metadata
from agentpost.db.models import STEP_VIDEO_UPLOADED
from agentpost.sources.base import ResolvedAssets

TIKTOK_API_BASE = "https://open.tiktokapis.com"
TIKTOK_INBOX_INIT_PATH = "/v2/post/publish/inbox/video/init/"
TIKTOK_DIRECT_INIT_PATH = "/v2/post/publish/video/init/"


class TikTokApiAdapter:
    """TikTok Content Posting API v2 adapter (inbox draft & direct post modes)."""

    name = "tiktok_api"
    supports_native_schedule = False
    max_schedule_ahead_days: int | None = 0

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client

    def validate_publication(self, pub: Any) -> list[str]:
        errors = validate_publication_metadata(pub)
        if pub.content_type != "tiktok":
            errors.append(f"TikTokApiAdapter does not support content_type {pub.content_type!r}")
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

        channel_cfg = getattr(pub.channel, "config", None) or {}
        publish_mode = str(channel_cfg.get("publish_mode") or "inbox").lower()
        if publish_mode not in {"inbox", "direct"}:
            raise ValidationError(f"Unsupported TikTok publish_mode: {publish_mode!r}")

        if dry_run:
            return PublishResult(
                status="published",
                remote_video_id=getattr(pub, "remote_video_id", None) or "dry-run-tiktok-id",
                remote_url="https://www.tiktok.com/@me",
                steps_completed=list(getattr(pub, "steps_completed", None) or []),
                quota_cost=0,
            )

        existing_id = getattr(pub, "remote_video_id", None)
        if existing_id:
            return PublishResult(
                status="published",
                remote_video_id=existing_id,
                remote_url=getattr(pub, "remote_url", None) or "https://www.tiktok.com/@me",
                steps_completed=list(
                    getattr(pub, "steps_completed", None) or [STEP_VIDEO_UPLOADED]
                ),
                quota_cost=0,
            )

        access_token = load_json_secret_field(
            self._settings, getattr(pub.channel, "credentials_ref", ""), "access_token"
        )
        video_bytes = assets.video_path.read_bytes()
        video_size = len(video_bytes)
        caption = format_tiktok_caption(pub.description or "", pub.hashtags or [])

        init_path = TIKTOK_DIRECT_INIT_PATH if publish_mode == "direct" else TIKTOK_INBOX_INIT_PATH
        init_payload: dict[str, Any] = {
            "source_info": {
                "source": "FILE_UPLOAD",
                "video_size": video_size,
                "chunk_size": video_size,
                "total_chunk_count": 1,
            }
        }
        if publish_mode == "direct":
            privacy_map = {
                "public": "PUBLIC_TO_EVERYONE",
                "unlisted": "MUTUAL_FOLLOW_FRIENDS",
                "private": "SELF_ONLY",
            }
            init_payload["post_info"] = {
                "title": caption or pub.title,
                "privacy_level": privacy_map.get(pub.privacy, "SELF_ONLY"),
            }

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }

        client = self._http_client or httpx.Client(timeout=60.0)
        close_client = self._http_client is None
        try:
            try:
                init_resp = client.post(
                    f"{TIKTOK_API_BASE}{init_path}",
                    headers=headers,
                    json=init_payload,
                )
            except httpx.TimeoutException as exc:
                raise AmbiguousUploadError(f"TikTok init request timed out: {exc}") from exc

            if 400 <= init_resp.status_code < 500 and init_resp.status_code != 429:
                raise PermanentPlatformError(
                    f"TikTok API rejected init (HTTP {init_resp.status_code}): {init_resp.text}"
                )
            init_resp.raise_for_status()

            body = init_resp.json()
            data = body.get("data", {})
            publish_id = str(data.get("publish_id") or "")
            upload_url = str(data.get("upload_url") or "")
            if not publish_id or not upload_url:
                raise PermanentPlatformError(f"TikTok init missing publish_id/upload_url: {body}")

            put_headers = {
                "Content-Type": "video/mp4",
                "Content-Range": f"bytes 0-{video_size - 1}/{video_size}",
            }
            try:
                put_resp = client.put(upload_url, headers=put_headers, content=video_bytes)
            except httpx.TimeoutException as exc:
                raise AmbiguousUploadError(
                    f"TikTok video upload PUT timed out (publish_id={publish_id}): {exc}"
                ) from exc

            if 400 <= put_resp.status_code < 500 and put_resp.status_code != 429:
                raise PermanentPlatformError(
                    f"TikTok upload rejected (HTTP {put_resp.status_code}): {put_resp.text}"
                )
            put_resp.raise_for_status()
        finally:
            if close_client:
                client.close()

        remote_url = "https://www.tiktok.com/tiktokstudio/content"
        steps = [STEP_VIDEO_UPLOADED]
        if on_step_complete is not None:
            on_step_complete(STEP_VIDEO_UPLOADED, publish_id, remote_url)

        warnings: list[str] = []
        if publish_mode == "inbox":
            warnings.append(
                "Uploaded to TikTok Inbox (draft). Open TikTok app/Studio to finalize posting."
            )

        return PublishResult(
            status="published",
            remote_video_id=publish_id,
            remote_url=remote_url,
            steps_completed=steps,
            quota_cost=0,
            warnings=warnings,
        )
