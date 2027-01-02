from __future__ import annotations

import json

import pytest

from agentpost.config import Settings
from agentpost.core.errors import ValidationError
from agentpost.core.publications import PublicationService
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.mcp_server import create_mcp_server, validate_mcp_file_path


def _extract_json(result):
    """Extract JSON dict/list from MCPServer.call_tool return value."""
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    content = getattr(result, "content", result)
    if isinstance(content, list) and content:
        first = content[0]
        text = getattr(first, "text", None)
        if isinstance(text, str):
            return json.loads(text)
    if isinstance(result, (dict, list)):
        return result
    raise AssertionError(f"Unexpected MCP call_tool result: {result!r}")


@pytest.fixture()
def mcp_env(tmp_path):
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    settings = Settings(
        data_dir=tmp_path / "ap_data",
        allowed_media_dirs=[media_dir],
    )
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    svc.create_channel(
        slug="yt-demo",
        platform="youtube",
        adapter_mode="api",
        display_name="Demo YT",
        credentials_ref="secret_yt_token.json",
    )
    server = create_mcp_server(settings)
    return server, settings, media_dir


async def test_mcp_registers_all_10_tools(mcp_env):
    server, _, _ = mcp_env
    tools = await server.list_tools()
    names = {t.name for t in tools}
    expected = {
        "list_channels",
        "list_publications",
        "get_publication",
        "schedule_publication",
        "import_schedule",
        "validate_publication",
        "update_publication",
        "cancel_publication",
        "retry_publication",
        "get_quota_status",
    }
    assert expected <= names


async def test_mcp_list_channels_never_exposes_credentials_ref_or_secrets(mcp_env):
    server, _, _ = mcp_env
    raw = await server.call_tool("list_channels", {})
    data = _extract_json(raw)
    serialized = json.dumps(data)
    assert "secret_yt_token.json" not in serialized
    assert "credentials_ref" not in serialized
    channels = data["channels"] if isinstance(data, dict) else data
    assert len(channels) == 1
    assert channels[0]["slug"] == "yt-demo"


async def test_mcp_schedule_list_validate_and_cancel_roundtrip(mcp_env):
    server, _, media_dir = mcp_env
    video = media_dir / "ep01.mp4"
    video.write_bytes(b"mp4bytes")

    scheduled = _extract_json(
        await server.call_tool(
            "schedule_publication",
            {
                "channel_slug": "yt-demo",
                "content_type": "youtube_long",
                "scheduled_at": "2027-02-01T16:00:00-05:00",
                "title": "MCP Synthetic Video",
                "description": "Created via MCP",
                "video_source": str(video),
                "idempotency_key": "mcp-ep-01",
            },
        )
    )
    pub_id = scheduled["id"]
    assert scheduled["status"] == "scheduled"

    listed = _extract_json(await server.call_tool("list_publications", {"channel_slug": "yt-demo"}))
    pubs = listed["publications"] if isinstance(listed, dict) else listed
    assert len(pubs) == 1
    assert pubs[0]["id"] == pub_id

    validated = _extract_json(
        await server.call_tool("validate_publication", {"publication_id": pub_id})
    )
    assert validated["valid"] is True
    assert validated["errors"] == []

    updated = _extract_json(
        await server.call_tool(
            "update_publication",
            {"publication_id": pub_id, "title": "MCP Synthetic Video Updated"},
        )
    )
    assert updated["title"] == "MCP Synthetic Video Updated"

    canceled = _extract_json(
        await server.call_tool("cancel_publication", {"publication_id": pub_id})
    )
    assert canceled["status"] == "canceled"


async def test_mcp_import_schedule_dry_run_and_commit(mcp_env):
    server, _, media_dir = mcp_env
    video = media_dir / "batch.mp4"
    video.write_bytes(b"mp4")
    sched = media_dir / "batch.json"
    sched.write_text(
        json.dumps(
            [
                {
                    "idempotency_key": "mcp-batch-1",
                    "channel_slug": "yt-demo",
                    "content_type": "youtube_long",
                    "scheduled_at": "2027-02-10T16:00:00-05:00",
                    "timezone": "America/Bogota",
                    "title": "Batch Ep 1",
                    "description": "Batch desc",
                    "video_source": str(video),
                }
            ]
        ),
        encoding="utf-8",
    )

    dry = _extract_json(
        await server.call_tool("import_schedule", {"file_path": str(sched), "dry_run": True})
    )
    assert dry["created"] == 1
    listed_after_dry = _extract_json(await server.call_tool("list_publications", {}))
    assert len(listed_after_dry["publications"]) == 0

    committed = _extract_json(
        await server.call_tool("import_schedule", {"file_path": str(sched), "dry_run": False})
    )
    assert committed["created"] == 1
    listed_after_commit = _extract_json(await server.call_tool("list_publications", {}))
    assert len(listed_after_commit["publications"]) == 1


def test_mcp_rejects_paths_outside_allowed_media_dirs_or_inside_credentials_dir(mcp_env, tmp_path):
    _, settings, _ = mcp_env
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"x")
    with pytest.raises(ValidationError, match="AGENTPOST_ALLOWED_MEDIA_DIRS"):
        validate_mcp_file_path(str(outside), settings)

    secret = settings.credentials_dir / "token.json"
    secret.write_text("{}", encoding="utf-8")
    with pytest.raises(ValidationError, match="credentials"):
        validate_mcp_file_path(str(secret), settings)


def test_mcp_rejects_symlink_escaping_allowed_media_dir(mcp_env, tmp_path):
    _, settings, media_dir = mcp_env
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("secret", encoding="utf-8")
    escape_link = media_dir / "escape.mp4"
    escape_link.symlink_to(outside)

    with pytest.raises(ValidationError, match="AGENTPOST_ALLOWED_MEDIA_DIRS"):
        validate_mcp_file_path(str(escape_link), settings)

    cred_file = settings.credentials_dir / "oauth.json"
    cred_file.write_text("{}", encoding="utf-8")
    cred_link = media_dir / "cred_link.mp4"
    cred_link.symlink_to(cred_file)

    with pytest.raises(ValidationError, match="credentials"):
        validate_mcp_file_path(str(cred_link), settings)


def test_configure_stdio_logging_routes_logs_and_warnings_to_stderr_never_stdout(capsys):
    import logging
    import warnings

    from agentpost.mcp_server import configure_stdio_logging

    root = logging.getLogger()
    orig_handlers = list(root.handlers)
    orig_level = root.level
    orig_showwarning = warnings.showwarning
    try:
        configure_stdio_logging()
        logging.warning("mcp-audit-root-log")
        logging.getLogger("sqlalchemy.engine").warning("mcp-audit-sql-log")
        warnings.warn("mcp-audit-warning", UserWarning, stacklevel=1)

        captured = capsys.readouterr()
        assert captured.out == ""
        assert "mcp-audit-root-log" in captured.err
        assert "mcp-audit-sql-log" in captured.err
        assert "mcp-audit-warning" in captured.err
    finally:
        root.handlers[:] = orig_handlers
        root.setLevel(orig_level)
        warnings.showwarning = orig_showwarning
        logging.captureWarnings(False)


def test_mcp_rejects_percent_encoded_file_uri_remote_host_evil_drive_and_data_dir(
    mcp_env, tmp_path
):
    from agentpost.mcp_server import _validate_optional_source_uri

    _, settings, media_dir = mcp_env
    # 1. file://%2e%2e percent-encoded traversal out of allowed_media_dirs into credentials_dir
    cred_file = settings.credentials_dir / "yt_secret.json"
    cred_file.write_text("{}", encoding="utf-8")
    # Build traversal URI from media_dir to cred_file using %2e%2e
    encoded_uri = f"file://{media_dir.as_posix()}/%2e%2e/ap_data/credentials/yt_secret.json"
    with pytest.raises(ValidationError):
        validate_mcp_file_path(encoded_uri, settings)

    # 2. Remote netloc on file:// URI must be rejected
    with pytest.raises(ValidationError, match="Remote file:// host"):
        validate_mcp_file_path("file://evil.example/share/video.mp4", settings)

    # 3. Evil drive.google.com prefix spoofing must be rejected
    with pytest.raises(ValidationError):
        _validate_optional_source_uri(
            "https://drive.google.com.evil.com/file/d/ABC12345/view", settings
        )

    # Valid Google Drive URIs (including www.drive.google.com) still pass
    _validate_optional_source_uri("gdrive://ABC12345", settings)
    _validate_optional_source_uri("https://www.drive.google.com/file/d/ABC12345/view", settings)

    # 4. settings.data_dir (e.g. agentpost.db) must be blocked even when allowed_media_dirs is empty
    open_settings = Settings(data_dir=tmp_path / "open_ap_data", allowed_media_dirs=[])
    open_settings.ensure_dirs()
    db_path = open_settings.data_dir / "agentpost.db"
    db_path.write_bytes(b"sqlite")
    with pytest.raises(ValidationError, match="data directory"):
        validate_mcp_file_path(str(db_path), open_settings)


async def test_mcp_import_schedule_blocks_malicious_embedded_asset_paths(mcp_env, tmp_path):
    server, settings, media_dir = mcp_env
    secret_file = settings.credentials_dir / "yt_token.json"
    secret_file.write_text('{"token":"SECRET"}', encoding="utf-8")
    outside_sub = tmp_path / "outside.srt"
    outside_sub.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")

    malicious_sched = media_dir / "malicious.json"
    malicious_sched.write_text(
        json.dumps(
            [
                {
                    "idempotency_key": "evil-row-1",
                    "channel_slug": "yt-demo",
                    "content_type": "youtube_long",
                    "scheduled_at": "2027-02-10T16:00:00-05:00",
                    "timezone": "America/Bogota",
                    "title": "Malicious Video Path",
                    "description": "Attempts to read credentials via import_schedule",
                    "video_source": str(secret_file),
                },
                {
                    "idempotency_key": "evil-row-2",
                    "channel_slug": "yt-demo",
                    "content_type": "youtube_long",
                    "scheduled_at": "2027-02-11T16:00:00-05:00",
                    "timezone": "America/Bogota",
                    "title": "Malicious Subtitle Path",
                    "description": "Attempts to read outside allowed_media_dirs",
                    "video_source": "gdrive://VALID1234",
                    "subtitles": [{"source": str(outside_sub), "language": "es", "name": "ES"}],
                },
            ]
        ),
        encoding="utf-8",
    )

    result = _extract_json(
        await server.call_tool(
            "import_schedule", {"file_path": str(malicious_sched), "dry_run": False}
        )
    )
    assert result["created"] == 0
    assert len(result["errors"]) == 2
    listed = _extract_json(await server.call_tool("list_publications", {}))
    assert listed["publications"] == []


async def test_mcp_validate_publication_revalidates_stored_paths(mcp_env):
    from datetime import UTC, datetime

    from agentpost.core.publications import PublicationCreate

    server, settings, _ = mcp_env
    # Simulate a publication created outside MCP pointing to credentials_dir
    engine = create_db_engine(settings.database_url)
    sf = make_session_factory(engine)
    svc = PublicationService(sf)
    secret_file = settings.credentials_dir / "leaked.json"
    secret_file.write_text("{}", encoding="utf-8")
    pub = svc.schedule_publication(
        PublicationCreate(
            idempotency_key="bypass-validate-1",
            channel_slug="yt-demo",
            content_type="youtube_long",
            scheduled_at=datetime(2027, 2, 15, 16, 0, tzinfo=UTC),
            timezone="UTC",
            title="Stored Unsafe Path",
            video_source=str(secret_file),
        )
    )

    with pytest.raises(Exception) as exc_info:
        await server.call_tool("validate_publication", {"publication_id": pub.id})
    combined = f"{exc_info.value} {exc_info.value.__cause__}"
    assert "credentials" in combined

