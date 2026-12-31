from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from agentpost.adapters.tiktok_api import TikTokApiAdapter
from agentpost.adapters.youtube_api import YouTubeApiAdapter
from agentpost.config import Settings
from agentpost.core.errors import (
    AmbiguousUploadError,
    PermanentPlatformError,
    QuotaExceededError,
)
from agentpost.db.models import STEP_CAPTIONS_UPLOADED, STEP_THUMBNAIL_SET, STEP_VIDEO_UPLOADED
from agentpost.sources.base import ResolvedAssets, ResolvedSubtitle


class _FakeRequest:
    def __init__(self, response, exc: Exception | None = None):
        self._response = response
        self._exc = exc

    def execute(self):
        if self._exc is not None:
            raise self._exc
        return self._response


class _FakeYouTubeSDK:
    def __init__(self, *, insert_exc: Exception | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.insert_exc = insert_exc

    def videos(self):
        sdk = self

        class _Videos:
            def insert(self, **kwargs):
                sdk.calls.append(("videos.insert", kwargs))
                return _FakeRequest({"id": "SYNTH_YT_ID_1"}, exc=sdk.insert_exc)

        return _Videos()

    def thumbnails(self):
        sdk = self

        class _Thumbnails:
            def set(self, **kwargs):
                sdk.calls.append(("thumbnails.set", kwargs))
                return _FakeRequest({"items": [{"default": {}}]})

        return _Thumbnails()

    def captions(self):
        sdk = self

        class _Captions:
            def insert(self, **kwargs):
                sdk.calls.append(("captions.insert", kwargs))
                return _FakeRequest({"id": "SYNTH_CAP_1"})

        return _Captions()


def _make_assets(tmp_path) -> ResolvedAssets:
    video = tmp_path / "video.mp4"
    video.write_bytes(b"mp4bytes")
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"jpgbytes")
    srt = tmp_path / "es.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHola\n", encoding="utf-8")
    return ResolvedAssets(
        video_path=video,
        thumbnail_path=thumb,
        subtitles=[ResolvedSubtitle(path=srt, language="es", name="Español")],
    )


def _make_pub(**overrides):
    now = datetime.now(UTC)
    defaults = dict(
        id="pub-1",
        content_type="youtube_long",
        scheduled_at=now + timedelta(days=3),
        timezone="America/Bogota",
        title="Synthetic Title",
        description="Synthetic Description",
        tags=["tag1", "tag2"],
        hashtags=[],
        category_id="27",
        language="es",
        privacy="public",
        synthetic_content=True,
        made_for_kids=False,
        video_source="/synthetic/video.mp4",
        thumbnail_source="/synthetic/thumb.jpg",
        subtitles=[{"source": "/synthetic/es.srt", "language": "es", "name": "Español"}],
        remote_video_id=None,
        remote_url=None,
        steps_completed=[],
        channel=SimpleNamespace(
            slug="yt-main",
            platform="youtube",
            adapter_mode="api",
            credentials_ref="yt.json",
            config={},
        ),
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_youtube_api_dry_run_returns_estimated_quota_without_sdk_calls(tmp_path):
    sdk = _FakeYouTubeSDK()
    adapter = YouTubeApiAdapter(Settings(data_dir=tmp_path), service_factory=lambda _ch: sdk)
    pub = _make_pub()
    assets = _make_assets(tmp_path)

    assert adapter.estimate_quota_cost(pub) == 1600 + 50 + 400
    res = adapter.publish(pub, assets, dry_run=True)
    assert res.status == "scheduled_remote"
    assert res.quota_cost == 2050
    assert sdk.calls == []


def test_youtube_api_future_publish_at_sets_private_and_returns_scheduled_remote(tmp_path):
    sdk = _FakeYouTubeSDK()
    adapter = YouTubeApiAdapter(Settings(data_dir=tmp_path), service_factory=lambda _ch: sdk)
    pub = _make_pub()
    assets = _make_assets(tmp_path)

    recorded_steps: list[tuple[str, str | None, str | None]] = []

    def on_step(step: str, vid: str | None, url: str | None):
        recorded_steps.append((step, vid, url))

    res = adapter.publish(pub, assets, dry_run=False, on_step_complete=on_step)
    assert res.status == "scheduled_remote"
    assert res.remote_video_id == "SYNTH_YT_ID_1"
    assert res.steps_completed == [STEP_VIDEO_UPLOADED, STEP_THUMBNAIL_SET, STEP_CAPTIONS_UPLOADED]
    assert recorded_steps[0][0] == STEP_VIDEO_UPLOADED
    assert recorded_steps[0][1] == "SYNTH_YT_ID_1"

    insert_kwargs = sdk.calls[0][1]
    assert insert_kwargs["body"]["status"]["privacyStatus"] == "private"
    assert "publishAt" in insert_kwargs["body"]["status"]
    assert insert_kwargs["body"]["status"]["containsSyntheticMedia"] is True


def test_youtube_api_resumes_after_partial_failure_without_reuploading_video(tmp_path):
    sdk = _FakeYouTubeSDK()
    adapter = YouTubeApiAdapter(Settings(data_dir=tmp_path), service_factory=lambda _ch: sdk)
    pub = _make_pub(
        remote_video_id="EXISTING_VID_99",
        remote_url="https://youtu.be/EXISTING_VID_99",
        steps_completed=[STEP_VIDEO_UPLOADED],
    )
    assets = _make_assets(tmp_path)

    res = adapter.publish(pub, assets, dry_run=False)
    call_names = [name for name, _ in sdk.calls]
    assert "videos.insert" not in call_names
    assert call_names == ["thumbnails.set", "captions.insert"]
    assert res.remote_video_id == "EXISTING_VID_99"
    assert res.quota_cost == 50 + 400


def test_youtube_api_timeout_during_video_insert_raises_ambiguous_upload_error(tmp_path):
    sdk = _FakeYouTubeSDK(insert_exc=TimeoutError("read timed out"))
    adapter = YouTubeApiAdapter(Settings(data_dir=tmp_path), service_factory=lambda _ch: sdk)
    pub = _make_pub()
    assets = _make_assets(tmp_path)

    with pytest.raises(AmbiguousUploadError):
        adapter.publish(pub, assets, dry_run=False)


def test_youtube_api_quota_and_4xx_errors_mapped_correctly(tmp_path):
    class _HttpErr(Exception):
        def __init__(self, status: int, content: bytes):
            self.resp = SimpleNamespace(status=status)
            self.content = content

    quota_sdk = _FakeYouTubeSDK(
        insert_exc=_HttpErr(403, b'{"error": {"errors": [{"reason": "quotaExceeded"}]}}')
    )
    adapter = YouTubeApiAdapter(Settings(data_dir=tmp_path), service_factory=lambda _ch: quota_sdk)
    with pytest.raises(QuotaExceededError):
        adapter.publish(_make_pub(), _make_assets(tmp_path), dry_run=False)

    bad_req_sdk = _FakeYouTubeSDK(
        insert_exc=_HttpErr(400, b'{"error": {"message": "Invalid title"}}')
    )
    adapter2 = YouTubeApiAdapter(
        Settings(data_dir=tmp_path), service_factory=lambda _ch: bad_req_sdk
    )
    with pytest.raises(PermanentPlatformError):
        adapter2.publish(_make_pub(), _make_assets(tmp_path), dry_run=False)


def test_tiktok_api_inbox_and_direct_publish_modes(tmp_path):
    settings = Settings(data_dir=tmp_path)
    settings.ensure_dirs()
    (settings.credentials_dir / "tt.json").write_text(
        json.dumps({"access_token": "SYNTHETIC_TT_TOKEN"}), encoding="utf-8"
    )

    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.path.endswith("/init/"):
            return httpx.Response(
                200,
                json={
                    "data": {
                        "publish_id": "tt_pub_123",
                        "upload_url": "https://upload.tiktokapis.test/put/123",
                    },
                    "error": {"code": "ok"},
                },
            )
        return httpx.Response(201, text="ok")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = TikTokApiAdapter(settings, http_client=client)
    assets = _make_assets(tmp_path)

    pub_inbox = _make_pub(
        content_type="tiktok",
        description="TikTok caption",
        hashtags=["#demo"],
        channel=SimpleNamespace(
            slug="tt-main",
            platform="tiktok",
            adapter_mode="api",
            credentials_ref="tt.json",
            config={"publish_mode": "inbox"},
        ),
    )
    res_inbox = adapter.publish(pub_inbox, assets, dry_run=False)
    assert res_inbox.status == "published"
    assert res_inbox.remote_video_id == "tt_pub_123"
    assert any("/inbox/video/init/" in u for u in seen_urls)

    seen_urls.clear()
    pub_direct = _make_pub(
        content_type="tiktok",
        description="TikTok direct",
        hashtags=["#demo"],
        channel=SimpleNamespace(
            slug="tt-main",
            platform="tiktok",
            adapter_mode="api",
            credentials_ref="tt.json",
            config={"publish_mode": "direct"},
        ),
    )
    res_direct = adapter.publish(pub_direct, assets, dry_run=False)
    assert res_direct.remote_video_id == "tt_pub_123"
    assert any("/post/publish/video/init/" in u for u in seen_urls)
