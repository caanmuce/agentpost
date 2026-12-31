# AgentPost · Project Rules & Agent Instructions

Single source of truth for all coding agents (**Antigravity**, **Claude Code**, **OpenAI Codex**). `CLAUDE.md` imports this file; edit here, do not duplicate.

## What AgentPost Is
Self-hosted, AGPL-3.0-only open-source (with optional commercial license), **MCP-first** video scheduler and uploader for **YouTube (long-form + Shorts)** and **TikTok** (extensible to more platforms via adapters). Built for creators who hit SaaS monthly limits (like Metricool's 20-post cap) and want coding agents to manage their publishing calendar end-to-end.

## Key Documents (Read First in a New Session)
1. **Design Spec:** `docs/superpowers/specs/2026-12-31-agentpost-design.md`
2. **Implementation Plan:** `docs/superpowers/plans/2026-12-31-agentpost-plan.md`

When starting implementation in a fresh session, execute the plan task-by-task using TDD (write failing test → verify fail → minimal implementation → verify pass → commit).

## Target Layout
```text
src/agentpost/
  config.py          # pydantic-settings configuration (.env + defaults)
  db/
    engine.py        # SQLAlchemy 2.0 engine/session (SQLite default, Postgres-ready)
    models.py        # Channel, Publication, UploadRun, QuotaLedger, Setting
    migrations/      # Alembic migrations
  core/
    validation.py    # Platform metadata & asset validation rules
    publications.py  # PublicationService (CRUD, state machine, dry-run)
    importers.py     # JSON, CSV, and Metricool-style Markdown schedule importers
    quota.py         # Daily per-channel YouTube API quota accounting
    license.py       # Optional, non-blocking Supporter/Pro license check
  sources/
    base.py          # AssetSource protocol + AssetMetadata
    local.py         # LocalFileSource
    gdrive.py        # GoogleDriveSource (ephemeral temp download + cleanup)
  adapters/
    base.py          # PlatformAdapter protocol + PublishResult
    youtube_api.py   # YouTube Data API v3 (resumable upload, thumbnail, .srt, publishAt)
    youtube_pw.py    # YouTube Studio Playwright adapter (persistent profile, Day-1 ready)
    tiktok_api.py    # TikTok Content Posting API v2 (draft/direct)
    tiktok_pw.py     # TikTok Studio Playwright adapter (persistent profile)
  worker/
    runner.py        # Due-job polling, idempotent step execution, exponential backoff
  mcp_server.py      # FastMCP server (stdio + Streamable HTTP /mcp)
  cli.py             # Typer + Rich CLI (`agentpost ...`)
  web/
    app.py           # FastAPI app mounting REST API, Jinja2/HTMX UI, and /mcp
    templates/       # Calendar, queue, publication detail, channels, MCP snippets, supporter settings
tests/               # pytest suite (unit + integration with mocked external APIs)
```

## Non-Negotiable Rules

### 1. Safety & Idempotency
- **Never double-upload:** Persist `remote_video_id` and completed steps to SQLite immediately after video upload succeeds, *before* attempting thumbnail or caption steps. Retries must skip already-completed steps.
- **Dry-run first:** Every adapter and importer must support `dry_run=True` with zero external side effects.

### 2. Timezones & Paths
- **No naive datetimes:** Store all timestamps in UTC (`datetime(..., tzinfo=timezone.utc)`). Convert to/from explicit IANA timezones (`zoneinfo.ZoneInfo`, default `America/Bogota`) only at UI/CLI/importer boundaries.
- **Cross-platform paths:** Use `pathlib.Path` everywhere. AgentPost must run on both **Linux (Docker/VPS)** and **Windows 10/11** (local Playwright desktop).

### 3. Security & Secrets
- **Never commit or leak secrets:** OAuth `client_secret.json`, `token.json`, browser profiles, `.env`, and `AGENTPOST_API_TOKEN` must never be committed, logged, or returned by any MCP tool or HTTP endpoint.
- Store credentials under `AGENTPOST_DATA_DIR/credentials/` (POSIX mode `0600`).
- Protect remote `/mcp` and mutating HTTP endpoints with bearer token auth when `AGENTPOST_API_TOKEN` is set or bound outside `127.0.0.1`.

### 4. Open-Source & Non-Blocking Monetization
- **Never paywall core features:** Unlimited scheduling, MCP, CLI, Google Drive/local sources, and all platform adapters must work 100% without a license key.
- The optional Supporter/Pro license (`AGENTPOST_LICENSE_KEY`) only toggles non-blocking extras (hiding the footer support banner, Supporter badge, multi-brand workspace label) and must degrade gracefully offline.

### 5. Code Quality & Verification
- Python `>=3.12`, strict type annotations, small focused modules.
- Isolate Playwright DOM selectors in dedicated selector dictionaries per platform so UI changes by YouTube/TikTok are easy to patch.
- Before committing any task, run:
  ```bash
  pytest -q
  ruff check .
  ```
- Never make live YouTube/TikTok/Google Drive network calls in automated tests — mock external HTTP/SDK/Playwright boundaries.
