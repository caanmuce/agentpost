# AgentPost v1 Implementation Plan

> **Note:** Historical document from the initial MIT draft; the active license is **AGPL-3.0-only** (see [LICENSE](../../../LICENSE) and [LICENSE-NOTICE.md](../../../LICENSE-NOTICE.md)).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build v1 of AgentPost — a self-hosted, MIT open-source, MCP-first video scheduler and uploader for YouTube (long-form + Shorts) and TikTok, supporting local files & Google Drive, dual API + Playwright adapters, a Typer CLI, an MCP server (`stdio` + `/mcp`), and a lightweight FastAPI + HTMX Web UI.

**Architecture:** Modular Python 3.12+ package under `src/agentpost/` with clean boundaries: SQLAlchemy 2.0 + SQLite persistence (`db/`), domain services + importers + quota + non-blocking license (`core/`), pluggable `AssetSource` (`sources/`), pluggable `PlatformAdapter` (`adapters/`), idempotent dispatch worker (`worker/`), FastMCP server (`mcp_server.py`), Typer CLI (`cli.py`), and FastAPI + Jinja2/HTMX Web UI (`web/`).

**Tech Stack:** Python 3.12+, FastAPI, Uvicorn, Typer, Rich, SQLAlchemy 2.0, Alembic, Pydantic v2 & pydantic-settings, `mcp` (FastMCP), `google-api-python-client`, `google-auth-oauthlib`, `httpx`, `Jinja2`, optional `playwright` extra, `pytest`, `ruff`.

**Spec:** `docs/superpowers/specs/2026-12-31-agentpost-design.md`

## Global Constraints

- Python `>=3.12`, cross-platform `pathlib.Path` (Linux Docker/VPS + Windows 10/11 desktop).
- All database timestamps stored in UTC; never accept or persist naive `datetime` objects; default display timezone `America/Bogota`.
- Never log, commit, or return credentials, OAuth tokens, cookies, or `AGENTPOST_API_TOKEN` in any CLI, HTTP, or MCP output.
- Core scheduling, MCP, CLI, sources, and adapters must work 100% without a license key; `AGENTPOST_LICENSE_KEY` is strictly non-blocking.
- Base `pyproject.toml` dependencies are API-only; `playwright` lives in `[project.optional-dependencies] playwright`.
- All automated tests mock external HTTP, Google/TikTok SDKs, and Playwright — zero live network calls in `pytest`.
- Verification gate before every commit: `pytest -q` and `ruff check .`.

## Review Focus

1. **Naive datetime / invalid timezone input** — passing a naive `datetime` or unknown timezone to `schedule_publication` or `ScheduleImporter` raises `ValidationError` instead of silently shifting publish times (tested in Task 3 & Task 4).
2. **Partial upload failure retry (YouTube)** — when video upload succeeds (`remote_video_id` saved) and thumbnail/caption fails, retrying skips `videos().insert` and runs only the remaining steps with zero duplicate upload (tested in Task 6 & Task 8).
3. **Temp file leak on upload error (`GoogleDriveSource`)** — when an adapter raises mid-upload, the materialized temporary `.mp4` is still deleted in `finally` (tested in Task 5).
4. **Insecure remote bind (`0.0.0.0` without token)** — `agentpost serve --host 0.0.0.0` refuses to start when `AGENTPOST_API_TOKEN` is unset unless `--allow-insecure-remote` is passed (tested in Task 11).
5. **Unreachable / HTTP 500 license server** — `LicenseService` degrades gracefully to `community` (or cached `supporter` within 14-day grace) and never raises or blocks scheduling/MCP (tested in Task 4).

---

## File Map

| Task | Files Created / Modified | Responsibility |
|---|---|---|
| 1 | `pyproject.toml`, `src/agentpost/__init__.py`, `src/agentpost/config.py`, `tests/test_config.py` | Package scaffolding, `Settings` via pydantic-settings, data/credentials dir helpers |
| 2 | `src/agentpost/db/engine.py`, `src/agentpost/db/models.py`, `alembic.ini`, `src/agentpost/db/migrations/`, `tests/test_db.py` | SQLAlchemy 2.0 models (`Channel`, `Publication`, `UploadRun`, `QuotaLedger`, `Setting`) + Alembic setup |
| 3 | `src/agentpost/core/errors.py`, `src/agentpost/core/validation.py`, `src/agentpost/core/publications.py`, `src/agentpost/core/quota.py`, `tests/test_publications.py` | Validation rules, `PublicationService` (CRUD, state machine, immutability of `scheduled_remote`), `QuotaTracker` |
| 4 | `src/agentpost/core/importers.py`, `src/agentpost/core/license.py`, `tests/test_importers.py`, `tests/test_license.py` | JSON / CSV / Metricool-style Markdown schedule importers + non-blocking `LicenseService` |
| 5 | `src/agentpost/sources/base.py`, `src/agentpost/sources/local.py`, `src/agentpost/sources/gdrive.py`, `src/agentpost/sources/registry.py`, `tests/test_sources.py` | `AssetSource` protocol, `LocalFileSource`, `GoogleDriveSource` (ephemeral temp download + cleanup) |
| 6 | `src/agentpost/adapters/base.py`, `src/agentpost/adapters/youtube_api.py`, `src/agentpost/adapters/tiktok_api.py`, `src/agentpost/adapters/registry.py`, `tests/test_adapters_api.py` | `PlatformAdapter` protocol, `YouTubeApiAdapter` (resumable + partial-step resume), `TikTokApiAdapter` |
| 7 | `src/agentpost/adapters/youtube_pw.py`, `src/agentpost/adapters/tiktok_pw.py`, `tests/test_adapters_pw.py` | Optional Playwright adapters with isolated selector tables and persistent profile auth |
| 8 | `src/agentpost/worker/runner.py`, `tests/test_worker.py` | Dispatch-eligible selection, quota pacing, idempotent execution, backoff retries, `scheduled_remote` → `published` |
| 9 | `src/agentpost/mcp_server.py`, `tests/test_mcp.py` | FastMCP server exposing all 10 MCP tools (`stdio` + Streamable HTTP helper) |
| 10 | `src/agentpost/cli.py`, `tests/test_cli.py` | Typer + Rich CLI (`init`, `channel`, `auth drive`, `import`, `validate`, `run-once`, `serve`, `mcp`, `status`) |
| 11 | `src/agentpost/web/auth.py`, `src/agentpost/web/app.py`, `src/agentpost/web/templates/*.html`, `tests/test_web.py` | FastAPI app mounting `/mcp`, `/api/*`, `/login`, and HTMX/Jinja2 calendar/queue/channels/supporter UI |
| 12 | `Dockerfile`, `docker-compose.yml`, `.github/workflows/ci.yml` | Slim API-only Docker packaging + GitHub Actions CI (`pytest`, `ruff`) |

---

### Task 1: Project Scaffolding & Configuration

**Files:**
- Create: `pyproject.toml`
- Create: `src/agentpost/__init__.py`
- Create: `src/agentpost/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - `Settings` (`pydantic_settings.BaseSettings`) with fields: `data_dir: Path`, `database_url: str`, `timezone: str`, `host: str`, `port: int`, `api_token: str | None`, `poll_interval_seconds: int`, `youtube_daily_quota: int`, `playwright_headless: bool`, `gdrive_credentials_file: Path | None`, `license_key: str | None`, `license_endpoint: str | None`.
  - `get_settings() -> Settings`
  - `Settings.credentials_dir -> Path` and `Settings.profiles_dir -> Path`

- [ ] **Step 1: Create `pyproject.toml` and `src/agentpost/__init__.py`**

Define package `agentpost` (`requires-python = ">=3.12"`), console script `agentpost = "agentpost.cli:app"`, core dependencies (`fastapi`, `uvicorn[standard]`, `typer`, `rich`, `sqlalchemy>=2.0`, `alembic`, `pydantic>=2.7`, `pydantic-settings`, `mcp`, `google-api-python-client`, `google-auth-oauthlib`, `httpx`, `jinja2`, `python-multipart`), optional extras `playwright = ["playwright>=1.49"]` and `dev = ["pytest>=8.0", "pytest-asyncio", "ruff>=0.8"]`.

- [ ] **Step 2: Write failing config tests in `tests/test_config.py`**

```python
def test_default_settings_expand_data_dir_and_timezone(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTPOST_DATA_DIR", str(tmp_path / ".agentpost"))
    s = get_settings()
    assert s.timezone == "America/Bogota"
    assert s.host == "127.0.0.1"
    assert s.port == 8765
    assert s.youtube_daily_quota == 10000
    assert s.credentials_dir == (tmp_path / ".agentpost" / "credentials")

def test_invalid_timezone_raises_validation_error(monkeypatch):
    monkeypatch.setenv("AGENTPOST_TIMEZONE", "Mars/Olympus")
    with pytest.raises(ValueError):
        get_settings()
```

- [ ] **Step 3: Run tests to verify failure**

Run: `pytest tests/test_config.py -v`
Expected: FAIL (`ModuleNotFoundError` or `ImportError`)

- [ ] **Step 4: Implement `Settings` and `get_settings()` in `src/agentpost/config.py`**

Validate `timezone` using `zoneinfo.ZoneInfo(v)`. Expand `~` on `data_dir` and `database_url`. Provide `ensure_dirs()` creating `data_dir`, `credentials_dir` (POSIX `0o700`), and `profiles_dir`.

- [ ] **Step 5: Run tests and lint**

Run: `pytest tests/test_config.py -v && ruff check .`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml src/agentpost/__init__.py src/agentpost/config.py tests/test_config.py
git commit -m "feat: scaffold agentpost package and pydantic settings"
```

---

### Task 2: Database Models & Alembic Migrations

**Files:**
- Create: `src/agentpost/db/__init__.py`
- Create: `src/agentpost/db/engine.py`
- Create: `src/agentpost/db/models.py`
- Create: `alembic.ini`
- Create: `src/agentpost/db/migrations/env.py`
- Create: `src/agentpost/db/migrations/versions/0001_initial.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: `Settings` from `agentpost.config`
- Produces:
  - `Base`, `Channel`, `Publication`, `UploadRun`, `QuotaLedger`, `Setting` (SQLAlchemy 2.0 ORM models matching Spec §5.1)
  - `create_db_engine(database_url: str) -> Engine`
  - `make_session_factory(engine: Engine) -> sessionmaker[Session]`
  - `init_db(engine: Engine) -> None`

- [ ] **Step 1: Write failing database tests in `tests/test_db.py`**

```python
def test_create_channel_and_publication_enforces_unique_idempotency_key(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/test.db")
    init_db(engine)
    Session = make_session_factory(engine)
    with Session() as db:
        ch = Channel(slug="yt-main", platform="youtube", adapter_mode="api", display_name="Main", credentials_ref="yt.json")
        db.add(ch)
        db.flush()
        p1 = Publication(
            idempotency_key="2027-01-02:youtube_long:dyatlov",
            channel_id=ch.id,
            content_type="youtube_long",
            status="scheduled",
            scheduled_at=datetime(2027, 1, 2, 21, 0, tzinfo=timezone.utc),
            timezone="America/Bogota",
            title="Paso Dyatlov",
            description="Desc",
            video_source="/tmp/v.mp4",
        )
        db.add(p1)
        db.commit()
        p2 = Publication(
            idempotency_key="2027-01-02:youtube_long:dyatlov",
            channel_id=ch.id,
            content_type="youtube_long",
            status="scheduled",
            scheduled_at=datetime(2027, 1, 2, 21, 0, tzinfo=timezone.utc),
            timezone="America/Bogota",
            title="Dup",
            description="Desc",
            video_source="/tmp/v.mp4",
        )
        db.add(p2)
        with pytest.raises(IntegrityError):
            db.commit()
```

- [ ] **Step 2: Run test to verify failure**

Run: `pytest tests/test_db.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `engine.py`, `models.py`, and initial Alembic migration**

Enable SQLite foreign keys (`PRAGMA foreign_keys=ON`) and WAL mode on SQLite connections. Store all datetimes via a `UTCDateTime` `TypeDecorator` that rejects naive datetimes on bind and always returns `timezone.utc` aware datetimes on load.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_db.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add alembic.ini src/agentpost/db tests/test_db.py
git commit -m "feat: add SQLAlchemy 2.0 models, UTC datetime type, and initial migration"
```

---

### Task 3: Validation, PublicationService & QuotaTracker

**Files:**
- Create: `src/agentpost/core/__init__.py`
- Create: `src/agentpost/core/errors.py`
- Create: `src/agentpost/core/validation.py`
- Create: `src/agentpost/core/publications.py`
- Create: `src/agentpost/core/quota.py`
- Test: `tests/test_publications.py`

**Interfaces:**
- Consumes: `Channel`, `Publication`, `UploadRun`, `QuotaLedger` from `agentpost.db.models`
- Produces:
  - `AgentPostError`, `ValidationError`, `ConflictError`, `NotFoundError`, `QuotaExceededError`
  - `PublicationCreate`, `PublicationUpdate` (Pydantic schemas)
  - `validate_publication_metadata(pub: Publication | PublicationCreate) -> list[str]`
  - `PublicationService(session_factory)` with methods: `create_channel(...)`, `list_channels()`, `schedule_publication(data: PublicationCreate) -> Publication`, `list_publications(...)`, `get_publication(pub_id: str)`, `update_publication(pub_id: str, patch: PublicationUpdate) -> Publication`, `cancel_publication(pub_id: str) -> Publication`, `retry_publication(pub_id: str) -> Publication`
  - `QuotaTracker(session_factory)` with methods: `get_used(channel_id: str, day_utc: str) -> int`, `record(channel_id: str, units: int, day_utc: str | None = None) -> int`, `can_afford(channel: Channel, units: int, day_utc: str | None = None) -> bool`

- [ ] **Step 1: Write failing tests in `tests/test_publications.py`**

Cover:
- `test_youtube_title_over_100_chars_and_tags_over_500_chars_fail_validation`
- `test_tiktok_caption_over_2200_chars_fails_validation`
- `test_naive_datetime_rejected_by_schedule_publication` *(Review Focus #1)*
- `test_update_or_cancel_scheduled_remote_raises_conflict_error`
- `test_retry_failed_publication_preserves_remote_video_id`
- `test_quota_tracker_enforces_daily_limit`

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_publications.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `errors.py`, `validation.py`, `publications.py`, `quota.py`**

Enforce Spec §3 limits (YouTube title `<=100`, description `<=5000`, total tags `<=500`, TikTok caption+hashtags `<=2200`), strict tz-aware `scheduled_at`, upsert-by-`idempotency_key` when not yet `uploading`/`scheduled_remote`/`published`, and `ConflictError` on mutating `uploading`/`scheduled_remote`/`published`.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_publications.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/core tests/test_publications.py
git commit -m "feat: add validation, PublicationService state machine, and QuotaTracker"
```

---

### Task 4: Schedule Importers (JSON, CSV, Metricool Markdown) & LicenseService

**Files:**
- Create: `src/agentpost/core/importers.py`
- Create: `src/agentpost/core/license.py`
- Test: `tests/test_importers.py`
- Test: `tests/test_license.py`

**Interfaces:**
- Consumes: `PublicationCreate`, `PublicationService` from `agentpost.core.publications`; `Settings` from `agentpost.config`
- Produces:
  - `ImportReport(created: int, updated: int, drafts: int, warnings: list[str], errors: list[str])`
  - `ScheduleImporter(service: PublicationService).import_file(path: Path, *, fmt: Literal["auto", "json", "csv", "markdown"] = "auto", dry_run: bool = True, **opts) -> ImportReport`
  - `LicenseStatus(tier: Literal["community", "supporter"], valid: bool, cached: bool, message: str)`
  - `LicenseService(settings: Settings, session_factory).get_status() -> LicenseStatus`

- [ ] **Step 1: Write failing tests in `tests/test_importers.py` and `tests/test_license.py`**

Cover:
- `test_import_json_dry_run_makes_no_db_writes`
- `test_import_csv_creates_publications_with_utc_conversion`
- `test_import_metricool_markdown_parses_long_short_and_tiktok_entries` (using exact `## 2 ene · Paso Dyatlov` format from Spec §5.9, creating `16:00` YouTube long + `18:00` YouTube Short + `18:00` TikTok in `America/Bogota`, marking missing assets as `draft` with warnings)
- `test_import_rejects_invalid_timezone_in_csv` *(Review Focus #1)*
- `test_license_absent_returns_community_without_blocking`
- `test_license_http_500_degrades_gracefully_and_respects_14_day_grace_cache` *(Review Focus #5)*

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_importers.py tests/test_license.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `importers.py` and `license.py`**

Support Spanish month abbreviations (`ene`, `feb`, `mar`, `abr`, `may`, `jun`, `jul`, `ago`, `sep`, `oct`, `nov`, `dic`) in Metricool Markdown parser. Cache valid `LicenseStatus` timestamp in `Setting` table (`license_cache`) for 14-day offline grace.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_importers.py tests/test_license.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/core/importers.py src/agentpost/core/license.py tests/test_importers.py tests/test_license.py
git commit -m "feat: add JSON/CSV/Metricool Markdown importers and non-blocking LicenseService"
```

---

### Task 5: Asset Sources (Local & Google Drive with Ephemeral Cleanup)

**Files:**
- Create: `src/agentpost/sources/__init__.py`
- Create: `src/agentpost/sources/base.py`
- Create: `src/agentpost/sources/local.py`
- Create: `src/agentpost/sources/gdrive.py`
- Create: `src/agentpost/sources/registry.py`
- Test: `tests/test_sources.py`

**Interfaces:**
- Consumes: `Settings` from `agentpost.config`
- Produces:
  - `AssetMetadata(uri: str, filename: str, size_bytes: int, extension: str)`
  - `AssetSource` Protocol (`supports(uri)`, `validate(uri) -> AssetMetadata`, `materialize(uri, dest_dir) -> Path`)
  - `AssetResolver(sources: list[AssetSource])` with context manager `resolve_for_publication(pub: Publication) -> Iterator[ResolvedAssets]` that ALWAYS cleans up temp files on exit.
  - `extract_gdrive_file_id(uri: str) -> str`

- [ ] **Step 1: Write failing tests in `tests/test_sources.py`**

Cover:
- `test_local_source_validates_existing_file_and_thumbnail_size_limit`
- `test_gdrive_extracts_id_from_uri_and_share_url`
- `test_gdrive_materialize_cleans_up_temp_file_even_when_caller_raises` *(Review Focus #3)*

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_sources.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `base.py`, `local.py`, `gdrive.py`, `registry.py`**

`GoogleDriveSource` loads source-level credentials from `settings.credentials_dir / "gdrive_token.json"` or `settings.gdrive_credentials_file` (supporting both OAuth token JSON and Service Account JSON). `AssetResolver.resolve_for_publication` creates a temporary directory via `tempfile.TemporaryDirectory()` so cleanup is guaranteed in `finally`.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_sources.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/sources tests/test_sources.py
git commit -m "feat: add LocalFileSource and GoogleDriveSource with guaranteed temp cleanup"
```

---

### Task 6: Official API Platform Adapters (`youtube_api` & `tiktok_api`)

**Files:**
- Create: `src/agentpost/adapters/__init__.py`
- Create: `src/agentpost/adapters/base.py`
- Create: `src/agentpost/adapters/youtube_api.py`
- Create: `src/agentpost/adapters/tiktok_api.py`
- Create: `src/agentpost/adapters/registry.py`
- Test: `tests/test_adapters_api.py`

**Interfaces:**
- Consumes: `Publication`, `Channel` from `agentpost.db.models`; `ResolvedAssets` from `agentpost.sources.base`
- Produces:
  - `PublishResult(status: Literal["published", "scheduled_remote"], remote_video_id: str, remote_url: str, steps_completed: list[str], quota_cost: int, warnings: list[str])`
  - `PlatformAdapter` Protocol (`name`, `supports_native_schedule`, `max_schedule_ahead_days`, `validate_publication`, `estimate_quota_cost`, `publish(pub, assets, *, dry_run=False, on_step_complete=None) -> PublishResult`)
  - `YouTubeApiAdapter`, `TikTokApiAdapter`, `AdapterRegistry`

- [ ] **Step 1: Write failing tests in `tests/test_adapters_api.py`**

Cover:
- `test_youtube_api_dry_run_returns_estimated_quota_without_sdk_calls`
- `test_youtube_api_future_publish_at_sets_private_and_returns_scheduled_remote`
- `test_youtube_api_resumes_after_partial_failure_without_reuploading_video` *(Review Focus #2: `pub.remote_video_id` already set → `videos().insert` is NOT called; only `thumbnails().set` and `captions().insert` run)*
- `test_tiktok_api_inbox_and_direct_publish_modes`

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_adapters_api.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `base.py`, `youtube_api.py`, `tiktok_api.py`, `registry.py`**

In `YouTubeApiAdapter.publish`, invoke `on_step_complete("video_uploaded", remote_video_id, remote_url)` immediately after `videos().insert` returns so the worker commits it before thumbnail/caption calls.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_adapters_api.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/adapters tests/test_adapters_api.py
git commit -m "feat: add PlatformAdapter protocol, YouTubeApiAdapter, and TikTokApiAdapter"
```

---

### Task 7: Optional Playwright Studio Adapters (`youtube_studio_pw` & `tiktok_studio_pw`)

**Files:**
- Create: `src/agentpost/adapters/youtube_pw.py`
- Create: `src/agentpost/adapters/tiktok_pw.py`
- Modify: `src/agentpost/adapters/registry.py`
- Test: `tests/test_adapters_pw.py`

**Interfaces:**
- Consumes: `PlatformAdapter`, `PublishResult` from `agentpost.adapters.base`; `Settings.profiles_dir`
- Produces:
  - `YouTubeStudioPlaywrightAdapter` (`supports_native_schedule=True`, `max_schedule_ahead_days=None`, isolated `YOUTUBE_SELECTORS` dict)
  - `TikTokStudioPlaywrightAdapter` (`supports_native_schedule=True`, `max_schedule_ahead_days=10`, isolated `TIKTOK_SELECTORS` dict)
  - `open_login_session(platform: str, profile_dir: Path) -> None` (interactive one-time login helper for `agentpost channel auth`)

- [ ] **Step 1: Write failing tests in `tests/test_adapters_pw.py`**

Cover:
- `test_playwright_missing_raises_clear_install_hint` (when `playwright` extra is not installed, raises actionable `RuntimeError` mentioning `pip install "agentpost[playwright]"`)
- `test_youtube_pw_dry_run_and_mocked_page_flow`
- `test_tiktok_pw_declares_10_day_schedule_window_and_mocked_flow`

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_adapters_pw.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `youtube_pw.py`, `tiktok_pw.py`, and register in `registry.py`**

Lazy-import `playwright.sync_api` inside adapter methods so base installs without `[playwright]` never fail on import.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_adapters_pw.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/adapters/youtube_pw.py src/agentpost/adapters/tiktok_pw.py src/agentpost/adapters/registry.py tests/test_adapters_pw.py
git commit -m "feat: add optional Playwright Studio adapters for YouTube and TikTok"
```

---

### Task 8: Queue Worker & Dispatch Runner

**Files:**
- Create: `src/agentpost/worker/__init__.py`
- Create: `src/agentpost/worker/runner.py`
- Test: `tests/test_worker.py`

**Interfaces:**
- Consumes: `PublicationService`, `QuotaTracker`, `AssetResolver`, `AdapterRegistry`
- Produces:
  - `RunSummary(processed: int, succeeded: int, failed: int, skipped_quota: int, promoted_published: int)`
  - `WorkerRunner(session_factory, adapter_registry, asset_resolver, quota_tracker)` with `run_once(*, dry_run: bool = False, limit: int | None = None, now: datetime | None = None) -> RunSummary`

- [ ] **Step 1: Write failing tests in `tests/test_worker.py`**

Cover:
- `test_run_once_promotes_past_scheduled_remote_to_published`
- `test_run_once_respects_adapter_lead_window_for_tiktok_api_vs_youtube_api`
- `test_run_once_stops_channel_when_daily_quota_reached_and_continues_other_channels`
- `test_partial_failure_persists_remote_video_id_and_retry_succeeds_without_duplicate` *(Review Focus #2)*

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_worker.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `WorkerRunner` in `src/agentpost/worker/runner.py`**

Order eligible `scheduled` publications by `scheduled_at ASC`, record `UploadRun` for every attempt, commit `remote_video_id` via `on_step_complete` callback immediately after video upload, increment `attempts` and set `failed` on exception (re-queuing up to `max_attempts` with exponential backoff).

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_worker.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/worker tests/test_worker.py
git commit -m "feat: add idempotent WorkerRunner with quota pacing and lead-window dispatch"
```

---

### Task 9: MCP Server (`stdio` + Streamable HTTP)

**Files:**
- Create: `src/agentpost/mcp_server.py`
- Test: `tests/test_mcp.py`

**Interfaces:**
- Consumes: `PublicationService`, `ScheduleImporter`, `QuotaTracker`, `AssetResolver`, `AdapterRegistry`
- Produces:
  - `create_mcp_server(settings: Settings) -> FastMCP` registering all 10 tools from Spec §5.5:
    `list_channels`, `list_publications`, `get_publication`, `schedule_publication`, `import_schedule`, `validate_publication`, `update_publication`, `cancel_publication`, `retry_publication`, `get_quota_status`
  - `run_stdio_mcp(settings: Settings) -> None`

- [ ] **Step 1: Write failing tests in `tests/test_mcp.py`**

Cover:
- `test_mcp_registers_all_10_tools`
- `test_mcp_schedule_list_validate_and_cancel_roundtrip`
- `test_mcp_list_channels_never_exposes_credentials_ref_or_secrets`
- `test_mcp_import_schedule_dry_run_and_commit`

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_mcp.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `src/agentpost/mcp_server.py`**

Return clean JSON-serializable dicts with ISO-8601 timestamps in both UTC and display timezone; explicitly omit `credentials_ref` and any token paths from tool outputs.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_mcp.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/mcp_server.py tests/test_mcp.py
git commit -m "feat: add FastMCP server with 10 scheduling and inspection tools"
```

---

### Task 10: CLI (`Typer` + `Rich`)

**Files:**
- Create: `src/agentpost/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `Settings`, `PublicationService`, `ScheduleImporter`, `WorkerRunner`, `run_stdio_mcp`, `open_login_session`
- Produces:
  - `app: typer.Typer` with commands: `init`, `channel add`, `channel list`, `channel auth`, `auth drive`, `import`, `validate`, `run-once`, `serve`, `mcp`, `status`

- [ ] **Step 1: Write failing CLI tests in `tests/test_cli.py`**

Use `typer.testing.CliRunner` to test `init`, `channel add`, `channel list`, `import --dry-run`, `status`, and `run-once --dry-run`.

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_cli.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `src/agentpost/cli.py`**

Include clear exit codes (0 success, 1 validation/runtime failure) and Rich tables for `status` and `channel list`.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_cli.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/cli.py tests/test_cli.py
git commit -m "feat: add Typer + Rich CLI for AgentPost"
```

---

### Task 11: FastAPI Web UI, Auth & `/mcp` Mount

**Files:**
- Create: `src/agentpost/web/__init__.py`
- Create: `src/agentpost/web/auth.py`
- Create: `src/agentpost/web/app.py`
- Create: `src/agentpost/web/templates/base.html`
- Create: `src/agentpost/web/templates/calendar.html`
- Create: `src/agentpost/web/templates/publication_detail.html`
- Create: `src/agentpost/web/templates/channels.html`
- Create: `src/agentpost/web/templates/login.html`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `Settings`, `PublicationService`, `QuotaTracker`, `LicenseService`, `WorkerRunner`, `create_mcp_server`
- Produces:
  - `create_app(settings: Settings, *, start_worker: bool = True) -> FastAPI`
  - `validate_bind_security(host: str, api_token: str | None, allow_insecure_remote: bool = False) -> None`

- [ ] **Step 1: Write failing tests in `tests/test_web.py`**

Cover:
- `test_remote_bind_without_api_token_raises_unless_allow_insecure_remote` *(Review Focus #4)*
- `test_api_and_mcp_require_bearer_token_when_configured`
- `test_web_ui_redirects_to_login_when_token_set_and_sets_httponly_cookie_on_valid_login`
- `test_calendar_channels_and_supporter_banner_render_on_localhost`
- `test_channels_page_shows_mcp_config_snippets_for_antigravity_claude_and_codex`

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_web.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `web/auth.py`, `web/app.py`, and Jinja2/HTMX templates**

Mount `/mcp` Streamable HTTP transport behind Bearer middleware when `api_token` is set. Render subtle non-blocking footer support banner when `LicenseStatus.tier == "community"`, hidden when `tier == "supporter"`.

- [ ] **Step 4: Run tests and lint**

Run: `pytest tests/test_web.py -v && ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/web tests/test_web.py
git commit -m "feat: add FastAPI Web UI, remote token/cookie auth, and /mcp HTTP mount"
```

---

### Task 12: Docker Packaging & GitHub Actions CI

**Files:**
- Create: `Dockerfile`
- Create: `docker-compose.yml`
- Create: `.github/workflows/ci.yml`

**Interfaces:**
- Consumes: `pyproject.toml`, `agentpost.cli:app`
- Produces: Slim API-only container image (~150–200 MB, non-root user, persistent `/data` volume) + CI workflow running `pytest -q` and `ruff check .` on Python 3.12.

- [ ] **Step 1: Write `Dockerfile`, `docker-compose.yml`, and `.github/workflows/ci.yml`**

Use `python:3.12-slim`, install `agentpost` (API-only, no Playwright/Chromium), run as non-root user `agentpost`, expose port `8765`, mount `/data` → `AGENTPOST_DATA_DIR=/data`.

- [ ] **Step 2: Verify full test suite and lint**

Run: `pytest -q && ruff check .`
Expected: All tests PASS, 0 ruff errors.

- [ ] **Step 3: Commit**

```bash
git add Dockerfile docker-compose.yml .github/workflows/ci.yml
git commit -m "chore: add slim API-only Docker packaging and GitHub Actions CI"
```
