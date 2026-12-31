from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentpost.core.errors import ValidationError
from agentpost.sources.base import AssetMetadata
from agentpost.sources.gdrive import GoogleDriveSource, extract_gdrive_file_id
from agentpost.sources.local import LocalFileSource
from agentpost.sources.registry import AssetResolver


def test_local_source_validates_existing_file_and_thumbnail_size_limit(tmp_path):
    video = tmp_path / "ep01.mp4"
    video.write_bytes(b"\x00" * 1024)
    big_thumb = tmp_path / "thumb.jpg"
    big_thumb.write_bytes(b"\xff" * (2 * 1024 * 1024 + 10))

    source = LocalFileSource()
    assert source.supports(str(video))
    assert source.supports(video.as_uri())

    meta = source.validate(str(video))
    assert meta.filename == "ep01.mp4"
    assert meta.extension == ".mp4"
    assert meta.size_bytes == 1024

    resolver = AssetResolver([source])
    pub = SimpleNamespace(
        content_type="youtube_long",
        video_source=str(video),
        thumbnail_source=str(big_thumb),
        subtitles=[],
    )
    errors = resolver.validate_publication_assets(pub)
    assert any("2 MB" in err for err in errors)


def test_gdrive_extracts_id_from_uri_and_share_url():
    assert extract_gdrive_file_id("gdrive://SYNTHETIC_FILE_ID_123") == "SYNTHETIC_FILE_ID_123"
    assert (
        extract_gdrive_file_id("https://drive.google.com/file/d/SYNTHETIC_URL_ID_456/view?usp=sharing")
        == "SYNTHETIC_URL_ID_456"
    )
    assert (
        extract_gdrive_file_id("https://drive.google.com/open?id=SYNTHETIC_OPEN_ID_789")
        == "SYNTHETIC_OPEN_ID_789"
    )
    with pytest.raises(ValidationError):
        extract_gdrive_file_id("https://example.com/not-drive")


def test_gdrive_materialize_cleans_up_temp_file_even_when_caller_raises(tmp_path):
    created_paths: list[Path] = []

    class FakeDriveClient:
        def get_metadata(self, file_id: str) -> AssetMetadata:
            return AssetMetadata(
                uri=f"gdrive://{file_id}",
                filename="synthetic_video.mp4",
                size_bytes=512,
                extension=".mp4",
            )

        def download_to_path(self, file_id: str, dest: Path) -> Path:
            dest.write_bytes(b"synthetic-mp4-bytes")
            created_paths.append(dest)
            return dest

    gdrive = GoogleDriveSource(client_factory=lambda: FakeDriveClient())
    resolver = AssetResolver([LocalFileSource(), gdrive])
    pub = SimpleNamespace(
        content_type="youtube_long",
        scheduled_at=datetime(2027, 1, 10, 21, 0, tzinfo=UTC),
        video_source="gdrive://SYNTHETIC_ID_001",
        thumbnail_source=None,
        subtitles=[],
    )

    with pytest.raises(RuntimeError, match="mid-upload failure"):
        with resolver.resolve_for_publication(pub) as assets:
            assert assets.video_path.is_file()
            assert assets.video_path.read_bytes() == b"synthetic-mp4-bytes"
            raise RuntimeError("mid-upload failure")

    assert len(created_paths) == 1
    assert not created_paths[0].exists()
    assert not created_paths[0].parent.exists()
