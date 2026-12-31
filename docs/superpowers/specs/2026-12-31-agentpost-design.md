# AgentPost — Design Document

> **Note:** Historical document from the initial MIT draft; the active license is **AGPL-3.0-only** (see [LICENSE](../../../LICENSE) and [LICENSE-NOTICE.md](../../../LICENSE-NOTICE.md)).

**Date:** 2026-12-31  
**Author:** Camilo Muñoz & Antigravity  
**Status:** Draft (ready for builder review and user approval)  
**License:** MIT (open-source, self-hosted)  
**Repository:** `caanmuce/agentpost` (private during v1 development; public upon v1 release)

---

## 1. Intent & The Why

Creators who publish consistently across YouTube (long-form + Shorts) and TikTok (for example, 3–4 episodes per week = 35–45+ posts/month) immediately hit the free-tier ceiling of tools like Metricool (20 scheduled posts/month) and are forced into recurring SaaS subscriptions just to queue their own videos.

At the same time, modern creators increasingly produce scripts, metadata, thumbnails, and schedules with coding agents (**Antigravity, Claude Code, Codex**). Existing schedulers are built for manual clicking in a browser, not for agents managing an entire content calendar.

**AgentPost** is a **self-hosted, open-source, MCP-first video scheduler and uploader**.
- **Phase 1 (this spec):** A rock-solid personal v1 that schedules and uploads batches of videos (starting with YouTube long-form, YouTube Shorts, and TikTok) from local folders or Google Drive, controllable from **Antigravity, Claude, and Codex via MCP**, from the **CLI**, or from a **lightweight web calendar UI**.
- **Phase 2 (future):** Public open-source release with an optional, non-intrusive **Supporter / Pro license** (VoiceStudio / Immich style) so the author can monetize without locking core features and without paying cloud infrastructure costs for free users.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Zero artificial post limits:** Schedule unlimited videos across months with timezone-aware timestamps (default configurable, e.g., `America/Bogota`).
2. **Agent-first via MCP:** Any MCP-compatible agent (Antigravity, Claude Code, Claude Desktop, OpenAI Codex) can inspect the calendar, validate assets, import a batch schedule, schedule/reschedule/cancel posts, and check quota/run logs.
3. **YouTube + TikTok in v1:**
   - YouTube long-form (`.mp4`, custom thumbnail, `.srt` captions, chapters in description, tags, synthetic-content flag, native `publishAt`).
   - YouTube Shorts (`.mp4`, `#Shorts` title/description, native `publishAt`).
   - TikTok (`.mp4`, caption + hashtags, scheduled execution).
4. **Works from Day 1 without waiting for platform audits:** Dual publishing engine per platform:
   - **Official API adapter** (`youtube_api`, `tiktok_api`) for headless/Docker/cloud use once OAuth apps are approved.
   - **Local Playwright adapter** (`youtube_studio_pw`, `tiktok_studio_pw`) using a persistent local browser profile so a solo creator can schedule dozens of videos immediately without Google/TikTok API audit delays.
5. **Drive-native & low-disk:** Read video/thumbnail/subtitle assets from local paths or Google Drive URLs/file IDs, downloading to a temporary cache only at upload time and cleaning up afterward.
6. **Non-blocking Supporter / Pro architecture:** Built-in optional `LICENSE_KEY` module (Polar.sh / Lemon Squeezy compatible) that never cripples core scheduling, MCP, or uploads.

### Non-Goals (explicitly out of v1)
- Hosted multi-tenant SaaS, user signup, billing backend, or Stripe webhooks (deferred to Phase 2 if a managed cloud is ever launched).
- Video editing, rendering, transcoding, or AI script/thumbnail generation (AgentPost only *validates, schedules, and publishes* ready assets).
- Instagram Reels, Facebook, X, or LinkedIn adapters in v1 (architecture must make adding them trivial via the `PlatformAdapter` protocol, but v1 ships YouTube + TikTok only).
- Analytics dashboards or comment moderation.

### Anti-Goals (what would make this a failure even if it works)
- **Silent double-uploads:** Retrying a failed step must never upload a duplicate copy of the same video to YouTube or TikTok.
- **Paywalling core features:** Core scheduling, unlimited posts, MCP, CLI, and adapters must remain 100% usable without a license key.
- **Leaking credentials:** OAuth tokens, browser profile cookies, API keys, and `.env` files must never be logged, committed, or returned by MCP tools.
- **Fragile monolith:** Platform-specific logic must never leak into the scheduler, database models, or MCP tool definitions.

---

## 3. Constraints

- **Language & runtime:** Python `>=3.12`.
- **License:** MIT (`LICENSE` file at repo root).
- **OS support:** Linux (Docker/VPS/CI) and Windows 10/11 (primary personal desktop for Playwright mode). All file paths must use `pathlib.Path`.
- **Database:** SQLite (`agentpost.db`) by default via SQLAlchemy 2.0 + Alembic migrations so switching to PostgreSQL later requires only changing `AGENTPOST_DATABASE_URL`.
- **Timestamps:** Stored in UTC in SQLite; accepted and displayed with explicit IANA timezone (default `AGENTPOST_TIMEZONE=America/Bogota`, `-05:00`). Never use naive `datetime` objects.
- **YouTube validation rules (enforced before upload and in `--dry-run`):**
  - Title `<= 100` characters.
  - Description `<= 5000` characters.
  - Total tags length `<= 500` characters.
  - Thumbnail size `<= 2 MB`, formats `.jpg`, `.jpeg`, `.png`.
  - Daily API quota budget configurable (default `10000` units/day; video upload = `1600`, thumbnail = `50`, caption = `400` → ~4–6 full videos/day under default quota).
- **TikTok validation rules:**
  - Caption + hashtags `<= 2200` characters.
  - Video `.mp4` / `.mov`.
- **Security:** Credentials stored under `~/.agentpost/credentials/` (or `AGENTPOST_DATA_DIR/credentials/`) with `0600` permissions on POSIX; never returned in API or MCP responses.

---

## 4. Approaches Considered

### Approach 1: Python (FastAPI + FastMCP + SQLite/SQLAlchemy + Worker + lightweight Web UI + Docker) — **Selected**
- **Pros:** Directly builds on proven Python YouTube API patterns (`google-api-python-client`, `google-auth-oauthlib`), first-class Playwright support in Python for Day-1 local scheduling, mature Python MCP SDK (`mcp` / `FastMCP`), single `pyproject.toml` + `Dockerfile` for both local desktop and future VPS/Cloud Run deployment.
- **Trade-offs:** If a complex multi-tenant SaaS UI with billing is built in Phase 2, a separate Next.js frontend may be added on top of the FastAPI REST API.

### Approach 2: Full-Stack TypeScript (Next.js + TypeScript MCP SDK + Postgres/SQLite)
- **Pros:** Single language across frontend and backend; smoother path if the primary goal were an immediate hosted SaaS.
- **Trade-offs:** Slower to reach a working personal v1; requires rewriting proven Python Google/YouTube upload logic; heavier runtime footprint for local self-hosted desktop users.

### Approach 3: MCP Wrapper over an existing open-source scheduler (e.g., Postiz)
- **Pros:** Fastest path for personal use if self-hosting Postiz.
- **Trade-offs:** Not an independent MIT-licensed product; bound to AGPL and upstream roadmap; still requires OAuth audits for self-hosted YouTube/TikTok API usage.

**Decision:** **Approach 1 (Python)** — fastest path to a reliable personal v1 with Day-1 Playwright + official API parity, clean MCP integration for Antigravity/Claude/Codex, and MIT open-source extensibility.

---

## 5. System Architecture

```text
┌────────────────────────────────────────────────────────────────────┐
│  Interfaces                                                        │
│  ┌──────────────┐   ┌───────────────────────┐   ┌───────────────┐ │
│  │  CLI (Typer) │   │ MCP Server (stdio +   │   │ Web UI        │ │
│  │  agentpost   │   │ Streamable HTTP)      │   │ (FastAPI +    │ │
│  └──────┬───────┘   │ Antigravity/Claude/   │   │  HTMX/Jinja2) │ │
│         │           │ Codex                 │   └───────┬───────┘ │
│         │           └───────────┬───────────┘           │         │
└─────────┼───────────────────────┼───────────────────────┼─────────┘
          └───────────────────────┼───────────────────────┘
                                  ▼
┌────────────────────────────────────────────────────────────────────┐
│  Core Service Layer (src/agentpost/core/)                          │
│  • PublicationService (CRUD, validation, dry-run, state machine)   │
│  • ScheduleImporter (JSON, CSV, Metricool-style Markdown)          │
│  • QuotaTracker (per-channel daily YouTube API unit accounting)    │
│  • LicenseService (optional Supporter/Pro key, never blocks core)  │
└──────────────┬─────────────────────────────────────┬──────────────┘
               ▼                                     ▼
┌──────────────────────────────┐     ┌──────────────────────────────┐
│  Persistence (SQLAlchemy 2)  │     │  Worker / Scheduler Loop     │
│  SQLite (default) / Postgres │     │  (APScheduler / async loop)  │
│  • channels                  │     │  • Polls due publications    │
│  • publications              │     │  • Enforces idempotency      │
│  • upload_runs               │     │  • Retries w/ exp. backoff   │
│  • quota_ledger              │     └──────────────┬───────────────┘
└──────────────────────────────┘                    │
                        ┌───────────────────────────┴────────────────┐
                        ▼                                            ▼
        ┌─────────────────────────────┐      ┌──────────────────────────────┐
        │ Asset Sources (Protocol)    │      │ Platform Adapters (Protocol) │
        │ • LocalFileSource           │      │ • youtube_api                │
        │ • GoogleDriveSource         │      │ • youtube_studio_pw          │
        │   (ephemeral temp download) │      │ • tiktok_api                 │
        └─────────────────────────────┘      │ • tiktok_studio_pw           │
                                             └──────────────────────────────┘
```

### 5.1 Data Model (`src/agentpost/db/models.py`)

- **`Channel`**
  - `id: str` (UUID), `slug: str` (unique, e.g. `mito-o-historia-yt`, `mito-o-historia-tt`)
  - `platform: Literal["youtube", "tiktok"]`
  - `adapter_mode: Literal["api", "playwright"]`
  - `display_name: str`
  - `credentials_ref: str` (relative filename inside `credentials/` or profile dir name — never raw secrets)
  - `daily_quota_limit: int | None` (default `10000` for `youtube` API, `None` otherwise)
  - `created_at: datetime` (UTC)

- **`Publication`**
  - `id: str` (UUID), `idempotency_key: str` (unique, e.g. `2027-01-02:youtube_long:dyatlov`)
  - `channel_id: str` (FK → `Channel.id`)
  - `content_type: Literal["youtube_long", "youtube_short", "tiktok"]`
  - `status: Literal["draft", "scheduled", "queued", "uploading", "scheduled_remote", "published", "failed", "canceled"]`
  - `scheduled_at: datetime` (UTC; exact publish timestamp)
  - `timezone: str` (IANA, e.g. `America/Bogota`)
  - `title: str`
  - `description: str`
  - `tags: list[str]` (JSON)
  - `hashtags: list[str]` (JSON)
  - `category_id: str | None` (e.g. `"27"` Education for YouTube)
  - `language: str` (default `"es"`)
  - `privacy: Literal["public", "unlisted", "private"]` (default `"public"`; for YouTube `publishAt`, API automatically sends `private` + `publishAt`)
  - `synthetic_content: bool` (default `False`)
  - `made_for_kids: bool` (default `False`)
  - `playlist_id: str | None`
  - `video_source: str` (local path or `gdrive://<file_id>`)
  - `thumbnail_source: str | None` (local path or `gdrive://<file_id>`)
  - `subtitles: list[dict]` (JSON: `[{"source": "...", "language": "es", "name": "Español"}]`)
  - `remote_video_id: str | None` (set immediately after upload succeeds — prevents duplicate re-uploads on partial failure of thumbnail/caption steps!)
  - `remote_url: str | None`
  - `attempts: int` (default `0`), `max_attempts: int` (default `3`), `last_error: str | None`
  - `created_at`, `updated_at` (UTC)

- **`UploadRun`**
  - `id: str`, `publication_id: str` (FK), `adapter: str`, `started_at`, `finished_at`, `outcome: Literal["success", "failed", "dry_run"]`, `steps_completed: list[str]` (JSON, e.g. `["video_uploaded", "thumbnail_set", "captions_uploaded"]`), `error_message: str | None`, `quota_cost: int`.

- **`QuotaLedger`**
  - `id: str`, `channel_id: str`, `day_utc: str` (`YYYY-MM-DD`), `units_used: int`.

### 5.2 Idempotency & Partial Failure Safety
A YouTube upload consists of up to 3 remote calls: (1) video upload (`1600` units), (2) thumbnail (`50` units), (3) `.srt` caption (`400` units).
- As soon as step (1) returns `remote_video_id`, the worker commits `remote_video_id` and `steps_completed = ["video_uploaded"]` to SQLite **before** attempting thumbnail/caption calls.
- If thumbnail or caption fails and the job retries, the adapter sees `remote_video_id` is already set and **skips video upload**, retrying only the incomplete steps.

### 5.3 Asset Sources (`src/agentpost/sources/`)
Protocol `AssetSource`:
- `supports(uri: str) -> bool`
- `validate(uri: str) -> AssetMetadata` (checks existence, extension, file size without downloading full video when possible)
- `materialize(uri: str, dest_dir: Path) -> Path` (context-managed or explicit cleanup after upload)

Implementations in v1:
1. `LocalFileSource`: accepts absolute/relative paths or `file://` URIs.
2. `GoogleDriveSource`: accepts `gdrive://<file_id>` or `https://drive.google.com/file/d/<file_id>/...`. Uses Google Drive API v3 (OAuth or service account) to fetch metadata in `validate()` and stream-download to temp dir in `materialize()`, deleting the temp file in `finally`.

### 5.4 Platform Adapters (`src/agentpost/adapters/`)
Protocol `PlatformAdapter`:
- `name: str`
- `validate_publication(pub: Publication) -> list[ValidationError]`
- `estimate_quota_cost(pub: Publication) -> int`
- `publish(pub: Publication, assets: ResolvedAssets, *, dry_run: bool = False) -> PublishResult`

Implementations in v1:
1. **`YouTubeApiAdapter` (`youtube_api`)**:
   - Resumable upload via `google-api-python-client` (`videos().insert`).
   - Supports `publishAt` (RFC 3339 UTC) → returns status `scheduled_remote` when `scheduled_at` is in the future, `published` when immediate.
   - Uploads custom thumbnail (`thumbnails().set`) and `.srt` captions (`captions().insert`).
   - Detects unverified-API-project lock warning and surfaces actionable message in run log.
2. **`YouTubeStudioPlaywrightAdapter` (`youtube_studio_pw`)**:
   - Launches Chromium with persistent user-data dir (`~/.agentpost/profiles/<channel_slug>`), so user logs in once (`agentpost auth login <channel_slug>`).
   - Automates YouTube Studio upload dialog: file upload, title, description, thumbnail, made-for-kids, synthetic content, `.srt` subtitle upload, and Schedule date/time.
   - Supports `headless=False` (default for first-time debugging/reliability) or `headless=True`.
3. **`TikTokApiAdapter` (`tiktok_api`)**:
   - Uses TikTok Content Posting API v2 (`POST /v2/post/publish/video/init/` + chunked upload).
   - Supports `inbox` (draft) mode for unverified apps and `direct` mode for audited apps.
   - Because TikTok API has no native `publishAt`, the AgentPost worker triggers upload when `now >= scheduled_at`.
4. **`TikTokStudioPlaywrightAdapter` (`tiktok_studio_pw`)**:
   - Persistent Chromium profile for TikTok Studio (`tiktok.com/tiktokstudio/upload`), uploads video, sets caption + hashtags, and uses TikTok Studio's native Schedule picker (up to TikTok's scheduling window, or immediate publish when due).

### 5.5 MCP Server (`src/agentpost/mcp_server.py`)
Built with the official Python `mcp` SDK (`FastMCP`):
- **Transports:**
  - `stdio` (`agentpost mcp`) — works out of the box with **Antigravity, Claude Code, Claude Desktop, and OpenAI Codex**.
  - `Streamable HTTP` mounted at `/mcp` on the FastAPI server (protected by optional `AGENTPOST_API_TOKEN` bearer token for remote/Docker use).
- **MCP Tools:**
  1. `list_channels()` → list configured channels (slug, platform, adapter_mode, quota status; never secrets).
  2. `list_publications(status?, channel_slug?, from_date?, to_date?)` → list scheduled/past publications.
  3. `get_publication(publication_id)` → full publication details + recent `UploadRun` history.
  4. `schedule_publication(channel_slug, content_type, scheduled_at, title, description, video_source, ...)` → validates and creates (or upserts by `idempotency_key`) a publication.
  5. `import_schedule(file_path, format="auto", dry_run=True)` → imports JSON, CSV, or Metricool-style Markdown schedules in bulk.
  6. `validate_publication(publication_id)` → runs metadata + asset checks without uploading.
  7. `update_publication(publication_id, ...)` → edits metadata or reschedules (only if not yet `published`/`uploading`).
  8. `cancel_publication(publication_id)` → marks `canceled`.
  9. `retry_publication(publication_id)` → resets `failed` → `scheduled` (preserving `remote_video_id` for idempotency).
  10. `get_quota_status(channel_slug?)` → remaining daily YouTube API units and queued uploads.

### 5.6 CLI (`src/agentpost/cli.py`)
Built with `Typer` + `Rich`:
- `agentpost init` — initializes data directory, `.env`, and SQLite DB.
- `agentpost channel add` / `list` / `auth <slug>` — registers channels and runs OAuth or Playwright login once.
- `agentpost import <file> [--dry-run]` — bulk-imports JSON, CSV, or Markdown schedule.
- `agentpost validate [--all | <id>]` — validates metadata + asset accessibility.
- `agentpost run-once [--dry-run] [--limit N]` — processes due publications once (great for cron/Windows Task Scheduler).
- `agentpost serve [--host 127.0.0.1] [--port 8765]` — runs FastAPI web UI + `/mcp` HTTP endpoint + background worker.
- `agentpost mcp` — runs MCP server over `stdio`.
- `agentpost status` — Rich table summary of upcoming queue, quota, and failures.

### 5.7 Web UI (`src/agentpost/web/`)
Lightweight, zero-build-step UI served by FastAPI (`Jinja2` + `HTMX` + minimal clean CSS):
- **Calendar & Queue View:** Monthly/list view showing YouTube Long (`16:00`), YouTube Short (`18:00`), and TikTok (`18:00`) slots with color-coded status badges (`scheduled`, `scheduled_remote`, `published`, `failed`).
- **Publication Detail / Edit Drawer:** Edit title, description, tags, scheduled time, trigger `Validate` / `Retry` / `Cancel`, inspect `UploadRun` logs.
- **Channels & Quota Page:** Connection status, daily YouTube quota bar, quick-copy MCP config snippets for **Antigravity**, **Claude Code**, and **Codex**.
- **Supporter / Pro Settings:** Non-intrusive footer link + settings box to enter an optional `LICENSE_KEY`. Never blocks any feature.

### 5.8 Non-Blocking Supporter / Pro License Module (`src/agentpost/core/license.py`)
- Reads `AGENTPOST_LICENSE_KEY` from env or SQLite settings.
- Validates asynchronously against a pluggable provider (Polar.sh / Lemon Squeezy license validation API) with a 14-day signed local grace cache so the app always works offline.
- When active: sets `tier = "supporter"`, hides the subtle "Support AgentPost" footer banner, shows a Supporter badge, and enables cosmetic/organizational extras (e.g., workspace branding/labels).
- When absent or offline: `tier = "community"` — **100% of scheduling, MCP, CLI, API, and Playwright features remain enabled without limits.**

---

### 5.9 Operational Semantics (Resolved from Builder Review)

1. **Dispatch Model & `scheduled_remote` → `published` Transition**
   - Each `PlatformAdapter` declares `supports_native_schedule: bool` and `max_schedule_ahead_days: int | None`:
     - `youtube_api`: `supports_native_schedule = True`, `max_schedule_ahead_days = None` (uploads eagerly ahead of `scheduled_at`, paced by daily quota budget).
     - `youtube_studio_pw`: `supports_native_schedule = True`, `max_schedule_ahead_days = None` (uploads eagerly in local session).
     - `tiktok_studio_pw`: `supports_native_schedule = True`, `max_schedule_ahead_days = 10` (eligible when `scheduled_at <= now + 10 days`).
     - `tiktok_api`: `supports_native_schedule = False`, `max_schedule_ahead_days = 0` (eligible only when `now >= scheduled_at`).
   - `run-once` selects all `scheduled` publications that are dispatch-eligible, ordered by earliest `scheduled_at` first, stopping per channel when the next upload would exceed `daily_quota_limit`.
   - On each worker tick / `run-once`, any `scheduled_remote` publication with `scheduled_at <= now` automatically transitions to `published` (no extra API polling quota consumed in v1).

2. **`ScheduleImporter` Formats**
   - **JSON (canonical):** Array of objects matching `PublicationCreate` fields.
   - **CSV:** Header columns `idempotency_key,channel_slug,content_type,scheduled_at,timezone,title,description,tags,hashtags,video_source,thumbnail_source,subtitle_source,privacy,synthetic_content` (`tags`/`hashtags` separated by `;`).
   - **Metricool-style Markdown:** Sections headed `## <DD mes> · <Name>` (Spanish month abbreviations `ene..dic`) with `**Estado:**`, `**Título:**`, `**Título short y TikTok:**`, `**Hashtags short y TikTok:**`, and a fenced code block ```` ``` ```` containing the full YouTube description (first paragraph reused for Short/TikTok + platform closing line). Accepts `year`, `youtube_channel`, `tiktok_channel`, `long_time="16:00"`, `short_time="18:00"`, and optional `assets_map` (entries without resolved video paths import as `draft` with warnings).

3. **Immutability of `scheduled_remote` in v1**
   - `PlatformAdapter` stays `publish`-only in v1.
   - `update_publication` and `cancel_publication` are permitted only for `draft`, `scheduled`, `queued`, and `failed`. Attempting to edit or cancel `uploading`, `scheduled_remote`, or `published` raises `ConflictError` with an actionable message directing the user to edit directly in YouTube/TikTok Studio.

4. **Google Drive Authentication (Source-Level)**
   - Independent of `Channel` so TikTok channels can freely reference `gdrive://<file_id>` assets.
   - Configured via `agentpost auth drive` (stores OAuth token at `AGENTPOST_DATA_DIR/credentials/gdrive_token.json`) or `AGENTPOST_GDRIVE_CREDENTIALS_FILE` (supports both OAuth desktop `client_secret.json` and Google Service Account JSON keys).

5. **Web UI & Remote Security**
   - Default bind is `127.0.0.1:8765` (no login required locally when `AGENTPOST_API_TOKEN` is unset).
   - Binding outside localhost (e.g., `0.0.0.0`) refuses to start unless `AGENTPOST_API_TOKEN` is set (or `--allow-insecure-remote` is passed explicitly).
   - When `AGENTPOST_API_TOKEN` is set: `/mcp` and `/api/*` require `Authorization: Bearer <token>`, and the HTMX Web UI requires signing in at `/login` (sets an `HttpOnly`, `SameSite=Lax` HMAC-signed session cookie).

6. **Packaging: Slim Docker vs. Optional Playwright Extra**
   - Base `pyproject.toml` dependencies are API-only; Playwright is an optional extra (`pip install "agentpost[playwright]"` + `playwright install chromium`) intended for desktop Windows/Linux use.
   - Default `Dockerfile` is slim (~150–200 MB, API-only, no Chromium).

---

## 6. Decisions Made vs. Left to the Builder

### Locked-in decisions
- Repository name: `caanmuce/agentpost` (MIT license, private until v1 release).
- Stack: Python 3.12+, FastAPI, Typer, SQLAlchemy 2.0 + Alembic + SQLite, `mcp` (FastMCP), `google-api-python-client`, optional `playwright` extra, `httpx`, `pydantic-settings`, `Jinja2` + `HTMX`.
- Both `api` and `playwright` adapter modes for YouTube and TikTok; `publish`-only adapter contract in v1.
- MCP transports: `stdio` + Streamable HTTP (`/mcp`).
- Timezone-aware UTC storage with configurable display timezone (`America/Bogota` default).
- Idempotency key + partial-step resume (`remote_video_id`) to guarantee zero duplicate uploads.
- Source-level Google Drive auth (`agentpost auth drive`).
- Single-token cookie auth for Web UI + Bearer auth for `/mcp` when exposed remotely.
- Non-blocking Supporter license model.

### Left to the builder
- Exact CSS styling and layout polish of the Jinja2/HTMX web UI.
- Exact Playwright DOM selectors (must be isolated in small selector constants per platform so UI updates by YouTube/TikTok are trivial to patch).
- Exact Polar.sh vs. Lemon Squeezy endpoint URLs (configurable via env var `AGENTPOST_LICENSE_ENDPOINT`, mocked in tests).
- Exact Alembic migration filenames.
