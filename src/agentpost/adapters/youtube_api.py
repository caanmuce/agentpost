from __future__ import annotations

import json
import socket
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from agentpost.adapters.base import PublishResult, StepCallback
from agentpost.config import Settings, set_secure_file_permissions
from agentpost.core.errors import (
    AmbiguousUploadError,
    PermanentPlatformError,
    QuotaExceededError,
    ValidationError,
)
from agentpost.core.validation import ensure_aware_utc, validate_publication_metadata
from agentpost.db.models import (
    STEP_CAPTIONS_UPLOADED,
    STEP_THUMBNAIL_SET,
    STEP_VIDEO_UPLOADED,
)
from agentpost.sources.base import ResolvedAssets

YOUTUBE_UPLOAD_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

QUOTA_VIDEO_UPLOAD = 1600
QUOTA_THUMBNAIL_SET = 50
QUOTA_CAPTION_INSERT = 400


def _classify_google_error(exc: Exception, *, during_video_upload: bool = False) -> Exception:
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionResetError, BrokenPipeError)):
        if during_video_upload:
            return AmbiguousUploadError(
                f"Video upload timed out before receiving remote_video_id: {exc}"
            )
        return exc

    resp = getattr(exc, "resp", None)
    status = getattr(resp, "status", None)
    raw_content = getattr(exc, "content", b"")
    text = raw_content.decode("utf-8", errors="ignore") if isinstance(raw_content, bytes) else str(
        raw_content
    )

    if status == 403 and ("quotaExceeded" in text or "dailyLimitExceeded" in text):
        return QuotaExceededError(f"YouTube API daily quota exceeded: {text or exc}")

    if isinstance(status, int) and 400 <= status < 500 and status != 429:
        return PermanentPlatformError(
            f"YouTube API rejected request (HTTP {status}): {text or exc}"
        )

    return exc


class YouTubeApiAdapter:
    """YouTube Data API v3 adapter supporting resumable uploads and partial-step resume."""

    name = "youtube_api"
    supports_native_schedule = True
    max_schedule_ahead_days: int | None = None

    def __init__(
        self,
        settings: Settings,
        *,
        service_factory: Callable[[Any], Any] | None = None,
    ) -> None:
        self._settings = settings
        self._service_factory = service_factory

    def validate_publication(self, pub: Any) -> list[str]:
        errors = validate_publication_metadata(pub)
        if pub.content_type not in {"youtube_long", "youtube_short"}:
            errors.append(f"YouTubeApiAdapter does not support content_type {pub.content_type!r}")
        return errors

    def estimate_quota_cost(self, pub: Any) -> int:
        completed = set(getattr(pub, "steps_completed", None) or [])
        has_remote_id = bool(getattr(pub, "remote_video_id", None))
        cost = 0
        if not has_remote_id and STEP_VIDEO_UPLOADED not in completed:
            cost += QUOTA_VIDEO_UPLOAD
        if getattr(pub, "thumbnail_source", None) and STEP_THUMBNAIL_SET not in completed:
            cost += QUOTA_THUMBNAIL_SET
        subtitles = getattr(pub, "subtitles", None) or []
        if subtitles and STEP_CAPTIONS_UPLOADED not in completed:
            cost += QUOTA_CAPTION_INSERT * len(subtitles)
        return cost

    def _build_service(self, channel: Any) -> Any:
        if self._service_factory is not None:
            return self._service_factory(channel)

        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        from agentpost.config import resolve_under_dir

        cred_ref = getattr(channel, "credentials_ref", "") or ""
        if not cred_ref:
            raise ValidationError(
                f"YouTube credentials not found for channel {channel.slug!r}. "
                f"Run `agentpost channel auth {channel.slug}` first."
            )
        token_path = resolve_under_dir(
            self._settings.credentials_dir, cred_ref, label="credentials_ref"
        )
        if not token_path.is_file():
            raise ValidationError(
                f"YouTube credentials not found for channel {channel.slug!r}. "
                f"Run `agentpost channel auth {channel.slug}` first."
            )

        creds = Credentials.from_authorized_user_file(str(token_path), YOUTUBE_UPLOAD_SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            token_path.write_text(creds.to_json(), encoding="utf-8")
            set_secure_file_permissions(token_path)

        return build("youtube", "v3", credentials=creds, cache_discovery=False)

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
        steps: list[str] = list(getattr(pub, "steps_completed", None) or [])
        warnings: list[str] = []

        if dry_run:
            return PublishResult(
                status=target_status,  # type: ignore[arg-type]
                remote_video_id=getattr(pub, "remote_video_id", None) or "dry-run-youtube-id",
                remote_url=getattr(pub, "remote_url", None) or "https://youtu.be/dry-run-youtube-id",
                steps_completed=steps,
                quota_cost=self.estimate_quota_cost(pub),
                warnings=warnings,
            )

        from googleapiclient.http import MediaFileUpload

        service = self._build_service(pub.channel)
        quota_used = 0
        video_id: str | None = getattr(pub, "remote_video_id", None)
        remote_url: str | None = getattr(pub, "remote_url", None)

        # Step 1: Upload video (skip if remote_video_id already persisted!)
        if not video_id and STEP_VIDEO_UPLOADED not in steps:
            status_body: dict[str, Any] = {
                "privacyStatus": "private" if is_future else pub.privacy,
                "selfDeclaredMadeForKids": bool(pub.made_for_kids),
            }
            if is_future:
                status_body["publishAt"] = scheduled_utc.isoformat().replace("+00:00", "Z")
            if getattr(pub, "synthetic_content", False):
                status_body["containsSyntheticMedia"] = True

            snippet: dict[str, Any] = {
                "title": pub.title,
                "description": pub.description or "",
                "defaultLanguage": pub.language or "es",
            }
            if pub.tags:
                snippet["tags"] = list(pub.tags)
            if pub.category_id:
                snippet["categoryId"] = str(pub.category_id)

            media = MediaFileUpload(str(assets.video_path), chunksize=-1, resumable=True)
            try:
                response = (
                    service.videos()
                    .insert(
                        part="snippet,status",
                        body={"snippet": snippet, "status": status_body},
                        media_body=media,
                    )
                    .execute()
                )
            except Exception as exc:
                classified = _classify_google_error(exc, during_video_upload=True)
                raise classified from exc

            video_id = str(response["id"])
            remote_url = f"https://youtu.be/{video_id}"
            quota_used += QUOTA_VIDEO_UPLOAD
            steps.append(STEP_VIDEO_UPLOADED)

            # Check if an unverified API project locked the video to private
            resp_status = response.get("status", {}) if isinstance(response, dict) else {}
            if (
                not is_future
                and pub.privacy == "public"
                and resp_status.get("privacyStatus") == "private"
            ):
                warnings.append(
                    "YouTube API kept the video private (unverified Google Cloud API project). "
                    "Publish manually in YouTube Studio or complete Google API audit."
                )

            if on_step_complete is not None:
                on_step_complete(STEP_VIDEO_UPLOADED, video_id, remote_url)

        assert video_id is not None
        remote_url = remote_url or f"https://youtu.be/{video_id}"

        # Step 2: Upload custom thumbnail
        if assets.thumbnail_path is not None and STEP_THUMBNAIL_SET not in steps:
            thumb_media = MediaFileUpload(str(assets.thumbnail_path))
            try:
                service.thumbnails().set(videoId=video_id, media_body=thumb_media).execute()
            except Exception as exc:
                classified = _classify_google_error(exc, during_video_upload=False)
                raise classified from exc
            quota_used += QUOTA_THUMBNAIL_SET
            steps.append(STEP_THUMBNAIL_SET)
            if on_step_complete is not None:
                on_step_complete(STEP_THUMBNAIL_SET, video_id, remote_url)

        # Step 3: Upload .srt captions
        if assets.subtitles and STEP_CAPTIONS_UPLOADED not in steps:
            for sub in assets.subtitles:
                cap_media = MediaFileUpload(str(sub.path), mimetype="application/octet-stream")
                try:
                    service.captions().insert(
                        part="snippet",
                        body={
                            "snippet": {
                                "videoId": video_id,
                                "language": sub.language,
                                "name": sub.name,
                                "isDraft": False,
                            }
                        },
                        media_body=cap_media,
                    ).execute()
                except Exception as exc:
                    classified = _classify_google_error(exc, during_video_upload=False)
                    raise classified from exc
                quota_used += QUOTA_CAPTION_INSERT
            steps.append(STEP_CAPTIONS_UPLOADED)
            if on_step_complete is not None:
                on_step_complete(STEP_CAPTIONS_UPLOADED, video_id, remote_url)

        return PublishResult(
            status=target_status,  # type: ignore[arg-type]
            remote_video_id=video_id,
            remote_url=remote_url,
            steps_completed=steps,
            quota_cost=quota_used,
            warnings=warnings,
        )


def load_json_secret_field(settings: Settings, credentials_ref: str, field: str) -> str:
    """Helper to read a single field from a JSON credential file under credentials_dir."""
    from agentpost.config import resolve_under_dir

    if not credentials_ref:
        raise ValidationError(f"Credentials file not found: {credentials_ref!r}")
    path = resolve_under_dir(settings.credentials_dir, credentials_ref, label="credentials_ref")
    if not path.is_file():
        raise ValidationError(f"Credentials file not found: {credentials_ref!r}")
    data = json.loads(path.read_text(encoding="utf-8"))
    val = str(data.get(field) or "").strip()
    if not val:
        raise ValidationError(f"Credentials file {credentials_ref!r} is missing {field!r}")
    return val
