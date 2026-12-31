# AgentPost Desktop Application & Cross-Platform Release — Design Document

> **Note:** Historical document from the initial MIT draft; the active license is **AGPL-3.0-only** (see [LICENSE](../../../LICENSE) and [LICENSE-NOTICE.md](../../../LICENSE-NOTICE.md)).

**Date:** 2026-12-31  
**Author:** Camilo Muñoz & Antigravity  
**Status:** Approved  
**License:** MIT (open-source, self-hosted)  
**Repository:** `caanmuce/agentpost`  
**Builds On:** [AgentPost v1 Design Spec](2026-12-31-agentpost-design.md)

---

## 1. Intent & The Why

AgentPost v1 (`main`) ships a working backend, CLI, MCP server, Docker image, and a basic read/edit Web UI. However, using it today still requires Python 3.12, a terminal, and CLI commands (`agentpost init`, `agentpost channel add`, `agentpost channel auth`, `agentpost import`, `agentpost serve`) — a hard barrier for non-technical creators and unnecessary friction for everyday calendar management.

Inspired by **VoiceStudio**, this milestone adds an installable **Desktop Application Release** for **Windows, macOS, and Linux** published directly on **GitHub Releases**:
- Creators download a single native installer (`.exe`/`.msi`, `.dmg`, or `.AppImage`/`.deb`), launch AgentPost without installing Python or opening a terminal, and manage channels, logins, video uploads, schedule imports, and queue execution visually.
- Closing the window minimizes AgentPost to the **system tray** so the background scheduler continues publishing scheduled YouTube/TikTok videos on time.
- Power users and coding agents (**Antigravity, Claude Code, OpenAI Codex**) continue to work seamlessly: the bundled desktop binary also serves `mcp` over `stdio` and `/mcp` over local HTTP, sharing the same `~/.agentpost` database and credentials directory.

---

## 2. Goals, Non-Goals, and Anti-Goals

### Goals
1. **Installable cross-platform desktop releases:** Automated GitHub Actions release pipeline producing native installers for **Windows** (NSIS `.exe` + `.msi`), **macOS** (`.dmg`), and **Linux** (`.AppImage` + `.deb`) on git tags (`v*`) and manual `workflow_dispatch`.
2. **Zero-terminal full visual workflow:** Upgrade the unified AgentPost Web UI so non-technical users can perform every core action visually (onboarding checklist, add/connect/delete channels, connect Google Drive, create new publications with native OS file pickers, import JSON/CSV/Markdown schedules with dry-run preview, inspect/retry/cancel runs, and trigger `Run Queue Now`).
3. **Background scheduling via System Tray:** Closing the window hides AgentPost to the system tray (with tray menu: *Open AgentPost*, *Run Queue Now*, *Open Data Folder*, *Quit AgentPost*).
4. **Compact installer with Day-1 Playwright support:** Keep installer size around ~60–90 MB (instead of ~450 MB) by detecting system Chrome/Edge (`channel="chrome"` / `"msedge"`) as a zero-download fallback for Playwright adapters, plus optional on-demand Chromium download from the UI.
5. **Single source of truth for UI & backend:** Both desktop users and Docker/CLI (`agentpost serve`) users share the exact same upgraded FastAPI + Jinja2/HTMX UI and Python core — zero duplicated frontends.
6. **1-click MCP integration for coding agents:** The Channels & MCP page displays copyable MCP snippets automatically pointing to the bundled sidecar binary path when running in desktop mode.

### Non-Goals
- **Paid OS code-signing certificates in the first release:** Windows SmartScreen and macOS Gatekeeper warnings for unsigned open-source binaries will be documented clearly in release notes; the release workflow will include optional signing env hooks so certificates can be enabled later without workflow rewrites.
- **Rewriting the UI into a separate React/Next.js SPA:** The existing FastAPI + Jinja2 + HTMX stack is kept and extended cleanly.
- **Auto-updater infrastructure (Squirrel/Tauri updater server):** Deferred to a later release; v1 desktop users download updates from GitHub Releases (an optional non-blocking "Check for updates" link to GitHub Releases is fine).
- **Cloud sync or hosted multi-tenant accounts:** Everything stays 100% local and self-hosted.

### Anti-Goals (what would make this a failure even if it works)
- **Orphaned Python sidecar processes:** Quitting the desktop app must cleanly terminate the spawned `agentpost-sidecar` child process so no zombie server holds ports or SQLite locks.
- **Multiple instances fighting over SQLite:** Launching AgentPost twice must focus the existing window via single-instance locking, never start a second concurrent worker.
- **Breaking headless Docker / CLI / API-only installs:** Base `pip install .` and the slim `Dockerfile` must remain API-only without requiring PyInstaller, Rust, or Playwright.
- **Exposing secrets in the UI or logs:** OAuth tokens, TikTok access tokens, and credentials paths must never be echoed back to HTML/JSON responses or desktop logs.
- **Paywalling desktop features:** MIT open-core remains 100% functional without a Supporter license key.

---

## 3. Constraints

- **OS Targets:** Windows 10/11 (`x86_64`), macOS (Apple Silicon `aarch64`, optional Intel `x86_64`), Linux (`x86_64`).
- **Localhost-only desktop binding:** The desktop sidecar always binds to `127.0.0.1` (tries port `8765` first so `/mcp` and bookmarks stay predictable; if `8765` is busy, picks an ephemeral free localhost port).
- **Shared data directory:** Uses `~/.agentpost` by default (overridable via `AGENTPOST_DATA_DIR`) so desktop UI, CLI, and MCP clients share the same SQLite DB, credentials (`0600` on POSIX), and Playwright profiles.
- **Frozen resource loading:** PyInstaller frozen binaries must bundle Jinja2 HTML templates (`src/agentpost/web/templates/*.html`) and Alembic migrations (`alembic.ini` + `src/agentpost/db/migrations/`) and resolve them reliably via `sys._MEIPASS` when frozen.
- **Security:** When `AGENTPOST_API_TOKEN` is set (e.g., remote Docker usage), all new mutating Web UI/API routes remain protected by existing `TokenAuthMiddleware`. In local desktop mode (`127.0.0.1`, `AGENTPOST_API_TOKEN` unset), no login wall is shown.
- **Automated tests:** All Python unit/integration tests remain fast, offline, and mocked (`pytest -q`, `ruff check .`). Rust/Tauri compilation is verified via `cargo check` / `cargo test` and GitHub Actions release builds.

---

## 4. Approaches Considered

### Approach 1: Tauri v2 (Native WebView + System Tray) + PyInstaller Python Sidecar + Upgraded Unified Web UI — **Selected**
- **How it works:** A lightweight Rust/Tauri v2 shell (`desktop/`) manages a bundled PyInstaller executable (`agentpost-sidecar`) as a Tauri `externalBin`. On startup, Tauri displays a dark splash screen while spawning `agentpost-sidecar serve --host 127.0.0.1 --port <port> --desktop`, waits for `/healthz`, and navigates the native WebView to `http://127.0.0.1:<port>/`. Native OS file/folder pickers are exposed to the Web UI via `tauri-plugin-dialog` when `window.__TAURI__` is present.
- **Pros:** Compact installer (~60–90 MB), rock-solid cross-platform system tray & single-instance support across Windows/macOS/Linux, reuses 100% of existing Python core and Jinja2/HTMX UI (improving Docker/web users simultaneously), first-class GitHub Actions packaging via `tauri-apps/tauri-action`.
- **Trade-offs:** Adds a small Rust/Tauri workspace under `desktop/` and a PyInstaller spec to maintain in CI.

### Approach 2: Pure Python Desktop (`pywebview` + `pystray` + PyInstaller + custom OS packagers)
- **How it works:** Single-language Python executable using `pywebview` for the window and `pystray` for the tray icon, wrapped separately with Inno Setup (Windows), `create-dmg` (macOS), and `appimagetool` (Linux).
- **Pros:** No Rust or Node toolchain required.
- **Trade-offs:** High maintenance burden across three separate OS installer scripts; `pywebview` + `pystray` main-thread event loop conflicts on macOS Cocoa and Linux GTK are notoriously fragile.

### Approach 3: Electron + Separate React/TypeScript SPA + Python Sidecar
- **How it works:** Electron desktop app with a brand-new React frontend calling FastAPI REST endpoints.
- **Pros:** Rich SPA interactivity and mature `electron-builder` ecosystem.
- **Trade-offs:** Much heavier downloads (~180–250 MB before browsers) and forces maintaining two separate UIs (React for desktop + Jinja2/HTMX for web/Docker).

**Decision:** **Approach 1 (Tauri v2 + PyInstaller Sidecar + Upgraded Unified Web UI)** — delivers the cleanest VoiceStudio-style desktop experience across Windows, macOS, and Linux with zero frontend duplication.

---

## 5. System Architecture

```text
┌──────────────────────────────────────────────────────────────────────┐
│  AgentPost Desktop (Tauri v2 Native Shell — desktop/src-tauri/)      │
│  • Single-instance guard (tauri-plugin-single-instance)              │
│  • System Tray: Open | Run Queue Now | Open Data Folder | Quit       │
│  • Native OS File/Folder Picker bridge (tauri-plugin-dialog)         │
│  • Splash screen while sidecar boots -> navigates to 127.0.0.1:PORT  │
└────────────────────────────────┬─────────────────────────────────────┘
                                 │ spawns & supervises (clean shutdown on Quit)
                                 ▼
┌──────────────────────────────────────────────────────────────────────┐
│  Bundled Python Sidecar (PyInstaller --onefile)                      │
│  `agentpost-sidecar-<target-triple>[.exe]`                           │
│  • `serve --host 127.0.0.1 --port <PORT> --desktop`                  │
│    -> Runs FastAPI Web UI + REST API + /mcp + Background Worker      │
│  • `mcp` (also callable directly by Antigravity / Claude / Codex)    │
└────────────────────────────────┬─────────────────────────────────────┘
                                 │ reads/writes
                                 ▼
┌──────────────────────────────────────────────────────────────────────┐
│  User Data Directory (~/.agentpost or AGENTPOST_DATA_DIR)            │
│  • agentpost.db (SQLite WAL)                                         │
│  • credentials/ (OAuth & TikTok tokens, 0600 POSIX)                  │
│  • profiles/ (Persistent Playwright browser profiles per channel)    │
└──────────────────────────────────────────────────────────────────────┘
```

### 5.1 Upgraded Unified Web UI (`src/agentpost/web/`)
All new UI flows live inside the existing FastAPI + Jinja2/HTMX app so both Desktop and `agentpost serve` users get the full experience:

1. **Onboarding & Worker Control Bar (`/` — `calendar.html`):**
   - When 0 channels exist, render a guided 3-step **Get Started** card: *(1) Add your first channel → (2) Connect your account → (3) Schedule or import your first video*.
   - Compact **Worker Status Bar** showing background worker state, queued count, failed/needs-review count, and two buttons: **Run Queue Now** (`POST /worker/run-now`) and **Dry-Run Queue** (`POST /worker/run-now?dry_run=1`) returning an immediate status banner (`processed`, `succeeded`, `failed`, `skipped_quota`, `promoted_published`).
   - Prominent **+ New Publication** and **Import Schedule** action buttons in the header.

2. **Visual New Publication Form (`/publications/new` — `publication_new.html`):**
   - Fields: Channel dropdown, Content Type (`youtube_long`, `youtube_short`, `tiktok`), Title, Description, Tags (comma/semicolon separated), Hashtags, Scheduled Date & Time (local timezone), Privacy (`public`/`unlisted`/`private`), Language, `synthetic_content`, `made_for_kids`, Video Source (local file path or `gdrive://` / Drive share URL), optional Thumbnail Source, optional `.srt` Subtitle Source, and Save as `scheduled` or `draft`.
   - When running inside Tauri (`window.__TAURI__`), a **Browse…** button next to Video, Thumbnail, and Subtitle opens the native OS file picker and fills in the absolute local path cleanly.
   - Submits to `POST /publications/new` → runs `PublicationService.schedule_publication` → redirects to `/publications/{id}` (or re-renders form with clear validation errors).

3. **Visual Schedule Importer (`/import` — `import.html`):**
   - Upload a `.json`, `.csv`, or Metricool-style `.md` file via `<input type="file">` (saved to a temporary file during request and cleaned up in `finally`).
   - Optional fields for Markdown schedules: `year`, `youtube_channel`, `tiktok_channel`, `assets_dir` (with native Tauri folder **Browse…** button in desktop mode).
   - Two-step safe flow: **Preview (Dry Run)** displays the exact `ImportReport` counts + warnings/errors without writing to SQLite; **Commit Import** applies it to SQLite and links back to the calendar.

4. **Visual Channel & Auth Management (`/channels` — `channels.html`):**
   - **Add Channel form** (`POST /channels/add`): slug (auto-suggested from display name), platform (`youtube` / `tiktok`), adapter mode (`playwright` recommended for Day-1 no-audit use, or `api`), display name, optional TikTok `publish_mode` (`inbox` / `direct`), daily quota limit.
   - **Delete Channel** (`POST /channels/{slug}/delete`) with confirmation.
   - **Connection Status & Visual Auth per channel:**
     - Shows a clear badge: **Connected** vs **Not Connected** (checks profile directory existence for Playwright or credential file existence for API — never exposes file contents or paths).
     - **Playwright channels:** clicking **Sign In in Browser** (`POST /channels/{slug}/auth/playwright`) opens a visible Chromium/Chrome/Edge window pointed at YouTube Studio or TikTok Studio with the channel's persistent profile (`profiles/<slug>`). Closing that browser window completes the session and saves cookies automatically (no terminal `Enter` prompt required in GUI mode!).
     - **YouTube API channels:** upload `client_secret.json` + click **Connect Google OAuth** (`POST /channels/{slug}/auth/youtube`), which runs `InstalledAppFlow.run_local_server(port=0, open_browser=True)` and stores the resulting token (`0600`) in `credentials/`.
     - **TikTok API channels:** password-masked input (`POST /channels/{slug}/auth/tiktok`) storing `{"access_token": ...}` (`0600`) in `credentials/`.
   - **Google Drive Source Connection card (`POST /auth/drive`):**
     - Shows Connected / Not Connected status.
     - Supports uploading either a Google Service Account JSON key (stored directly as `credentials/gdrive_service_account.json`, `0600`) or an OAuth `client_secret.json` to trigger `InstalledAppFlow` storing `credentials/gdrive_token.json` (`0600`).
   - **Browser Engine Readiness card:**
     - Detects whether Playwright Chromium or system Chrome/Edge is available for Day-1 Playwright mode.
     - If Playwright is installed and no browser binary is detected, offers a **Download Chromium** button (`POST /setup/playwright-install`) that runs installation in the background and reports progress/status.
   - **MCP Config Snippets (with 1-click Copy):**
     - When `AGENTPOST_DESKTOP_MODE=1` and `AGENTPOST_SIDECAR_PATH` is provided by Tauri, snippets for Antigravity, Claude Code, and Codex automatically reference the bundled sidecar executable (`["mcp"]`), so desktop users can connect coding agents without installing Python!

### 5.2 Playwright System Browser Fallback (`src/agentpost/adapters/youtube_pw.py`, `tiktok_pw.py`)
To keep desktop installers lightweight (~60–90 MB instead of ~450 MB):
- Add a helper `detect_playwright_browser_channel() -> tuple[str | None, str]` that checks:
  1. Whether Playwright's managed Chromium executable is already installed;
  2. Otherwise detects system-installed Google Chrome (`channel="chrome"`) or Microsoft Edge (`channel="msedge"`) on Windows/macOS/Linux;
  3. Falls back with an actionable message pointing users to click *Download Chromium* in the UI (or run `playwright install chromium`).
- Add `open_gui_login_session(platform: str, profile_dir: Path)` that launches the persistent Chromium/Chrome/Edge window and waits until the user closes the browser window (`page.wait_for_event("close", timeout=0)` / context close), eliminating the CLI `input(...)` requirement when triggered from the Web UI / Desktop app.

### 5.3 Frozen Sidecar Entrypoint & Resource Resolution
- **Resource helper (`src/agentpost/resources.py`):** Resolves `templates/` and `alembic` paths cleanly whether running from source, wheel, or PyInstaller frozen bundle (`getattr(sys, "_MEIPASS", None)`).
- **Sidecar entrypoint (`src/agentpost/desktop_entry.py`):** Thin wrapper invoked by PyInstaller calling `multiprocessing.freeze_support()` before dispatching:
  - `agentpost-sidecar serve --host 127.0.0.1 --port <N> --desktop`
  - `agentpost-sidecar mcp` (stdio MCP server with stderr-only logging)
  - Full CLI subcommand pass-through (`cli.app()`) so the single frozen binary serves both GUI sidecar and CLI/MCP!
- **PyInstaller spec & build helper (`packaging/build_sidecar.py`):**
  - Builds a `--onefile` executable named `agentpost-sidecar-<rust-target-triple>[.exe]` placed directly into `desktop/src-tauri/binaries/` (the exact convention required by Tauri v2 `bundle.externalBin`).
  - Bundles `src/agentpost/web/templates`, `alembic.ini`, `src/agentpost/db/migrations`, and explicitly collects Playwright's Python package + Node driver data (`--collect-data playwright`) while excluding browser binaries.
  - Declares required hidden imports (`uvicorn`, `sqlalchemy.dialects.sqlite`, `mcp`, `googleapiclient`, `google_auth_oauthlib`, `agentpost.*`). Note: measure cold-start time and binary size in the first CI build to verify `--onefile` vs `--onedir` trade-offs.
  - Includes optional `desktop` extra in `pyproject.toml` (`pyinstaller>=6.10`) so base `pip install .` and slim Docker stay unaffected.

### 5.4 Tauri v2 Native Shell (`desktop/`)
```text
desktop/
  package.json                 # Minimal scripts + @tauri-apps/cli devDependency
  ui/
    splash.html                # Dark-themed loading & error-recovery screen
  src-tauri/
    Cargo.toml                 # tauri 2, tauri-plugin-shell, single-instance, dialog, opener
    tauri.conf.json            # App metadata, window config, externalBin, bundle targets
    capabilities/default.json  # Scoped permissions (dialog, opener — NEVER shell:allow-execute for WebView!)
    icons/                     # Generated cross-platform AgentPost icons (.ico, .icns, .png)
    src/
      main.rs                  # Windows subsystem flag + calls lib::run()
      lib.rs                   # Single-instance, port selection, ephemeral shutdown token, process-tree kill, tray menu
```

Key Tauri runtime behaviors:
- **Port selection:** Probes `127.0.0.1:8765` via `TcpListener::bind`; if available uses `8765`, otherwise binds `127.0.0.1:0` to claim a free local port.
- **Sidecar spawn & health poll:** Generates a per-launch random `AGENTPOST_DESKTOP_SHUTDOWN_TOKEN` and spawns `agentpost-sidecar` with `["serve", "--host", "127.0.0.1", "--port", port, "--desktop"]` and env `AGENTPOST_DESKTOP_MODE=1`, `AGENTPOST_SIDECAR_PATH=<resolved path>`, `AGENTPOST_DESKTOP_SHUTDOWN_TOKEN=<token>`. Polls `GET http://127.0.0.1:<port>/healthz` every 250 ms (up to 30s). When HTTP 200 arrives, navigates the main WebView to `http://127.0.0.1:<port>/`.
- **Clean process-tree shutdown:** Because PyInstaller `--onefile` spawns an unpacked child process from its bootloader, Tauri manages the sidecar inside a **Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`)** on Windows and a dedicated **POSIX process group (`setpgid` / `killpg`)** on macOS/Linux. On Tray → **Quit AgentPost** (or app exit), Tauri sends `POST /api/desktop/shutdown` with `X-AgentPost-Shutdown-Token` (registered only when `--desktop` is active) and then terminates the entire process tree so zero orphan processes survive.
- **Close-to-tray:** Intercepts `WindowEvent::CloseRequested`, prevents exit, and hides the window to the tray so the background worker keeps uploading scheduled videos.
- **Native dialog bridge:** Exposes native OS file/folder pickers via `tauri-plugin-dialog` scoped strictly to `http://127.0.0.1:*` in `capabilities/default.json` — **never** granting `shell:allow-execute` to the WebView (sidecar execution lives strictly in Rust backend code).

### 5.5 GitHub Actions Release Workflow (`.github/workflows/release.yml`)
- Trigger: `push` tags matching `v*` (e.g. `v0.2.0`) and `workflow_dispatch`.
- Build matrix:
  1. `windows-latest` (`x86_64-pc-windows-msvc`) → NSIS `.exe` installer + `.msi`
  2. `macos-latest` (`aarch64-apple-darwin`) → `.dmg` (with ad-hoc `codesign --force --deep --sign -` so Apple Silicon does not report a corrupted bundle)
  3. `ubuntu-22.04` (`x86_64-unknown-linux-gnu`) → `.AppImage` + `.deb`
- Steps per OS runner:
  1. Checkout + Python 3.12 + Rust stable + Node 22 + Linux WebKitGTK system libs (on Ubuntu).
  2. `pip install ".[playwright,desktop]"` (Playwright Python SDK + driver included in sidecar; browser binaries NOT downloaded into the installer).
  3. `python packaging/build_sidecar.py` → produces `desktop/src-tauri/binaries/agentpost-sidecar-<target-triple>[.exe]`.
  4. Smoke-test sidecar binary (`--help`, cold-start timing/size log, and `/healthz` check).
  5. Run `tauri-apps/tauri-action` to bundle OS installers (applying ad-hoc `codesign` on macOS when no Apple Developer identity is configured).
  6. On `v*` tag pushes: compute `SHA256SUMS.txt` and attach all installers + checksums to a **Draft** GitHub Release with unsigned-binary guidance. On `workflow_dispatch`: upload workflow artifacts only (no Release created).

### 5.6 Operational, Security & Release Semantics (Resolved from Builder & User Review)

1. **Local/Desktop vs. Remote/Docker UI Gating:**
   - Interactive local-browser actions (`POST /channels/{slug}/auth/playwright`, `POST /channels/{slug}/auth/youtube` local OAuth, `POST /auth/drive` local OAuth, and `POST /setup/playwright-install`) are enabled only when running locally/desktop (`is_loopback_host(settings.host)` or `AGENTPOST_DESKTOP_MODE=1`).
   - All interactive browser/OAuth flows (`open_gui_login_session`, `InstalledAppFlow.run_local_server`) run **outside the FastAPI `asyncio` event loop** (dedicated worker thread/subprocess tracked in an in-memory job registry with timeout and cancellation, polled via HTMX) so the Web UI and scheduler never freeze.
   - When bound remotely (Docker/VPS), those local-browser endpoints return `400` and the UI switches to headless-safe flows: uploading a pre-authorized `token.json` for `youtube_api`, uploading a Service Account JSON key for Google Drive (with a clear reminder to share the target Drive folder with the service account's `client_email`), entering a TikTok access token, and CLI OAuth instructions.

2. **Localhost Security Without `AGENTPOST_API_TOKEN`:**
   - FastAPI validates `Host` and `Origin` (or `Referer`) headers on mutating requests when running in local/desktop mode to defend against CSRF and DNS rebinding attacks (only allowing loopback hosts `127.0.0.1`, `localhost`, `[::1]`).
   - `POST /api/desktop/shutdown` is registered **only** when `--desktop` is passed and requires constant-time verification of `X-AgentPost-Shutdown-Token` matching `AGENTPOST_DESKTOP_SHUTDOWN_TOKEN`.
   - Jinja2 templates must **never** use `|safe` on external/user metadata (titles, descriptions, errors, filenames).
   - `capabilities/default.json` never grants `shell:allow-execute` to the WebView.
   - `AGENTPOST_ALLOWED_MEDIA_DIRS` restricts paths supplied via **MCP tools** only; local files explicitly chosen by the human user through the native Tauri file picker in the Desktop UI are not blocked by `allowed_media_dirs`.

3. **UI-Configurable Timezone & Runtime Settings (SQLite `settings`):**
   - Precedence: explicit `AGENTPOST_TIMEZONE` env var > SQLite `settings["timezone"]` > OS-detected IANA timezone (in desktop mode) > default **`UTC`**.
   - `/channels` exposes a **Workspace Preferences** form (`POST /settings/preferences`) to save `timezone` (validated against `zoneinfo.ZoneInfo`) and `playwright_headless` (`true`/`false`) into SQLite `settings`, so desktop users never need `.env` or a terminal.

4. **Ephemeral Mount & Non-Default Port Handling for MCP Snippets:**
   - On fixed installations (Windows installed `.exe`, macOS `/Applications/AgentPost.app`, Linux `.deb`), MCP snippets default to `stdio` pointing at `AGENTPOST_SIDECAR_PATH` (`["mcp"]`).
   - When `AGENTPOST_SIDECAR_PATH` is inside an ephemeral mount (`/tmp/.mount_` on Linux AppImage or `/Volumes/` on macOS `.dmg`), the UI detects this and displays Streamable HTTP (`http://127.0.0.1:<port>/mcp`) snippets with a note explaining that stdio requires a fixed install (`.deb` or dragging `.app` to `/Applications`).
   - When the desktop sidecar falls back to a port other than `8765`, the MCP card displays a clear notice showing the active port (`http://127.0.0.1:<active_port>/mcp`).

5. **Channel Deletion (`PublicationService.delete_channel` & `POST /channels/{slug}/delete`):**
   - Deletion is **blocked** (`ConflictError`) if the channel has any active, in-flight, or pending-resolution publications (`uploading`, `scheduled`, `scheduled_remote`, `needs_review`, `paused_quota`) so idempotency and audit trails are never silently wiped.
   - When no blocking publications exist, `delete_channel` deletes the channel and cleans up its on-disk artifacts (`profiles/<slug>/`, and `credentials/<credentials_ref>` **only if no other channel shares the same `credentials_ref`**).

6. **Tauri Bundle Identifier & GitHub Release Publishing Policy:**
   - Permanent reverse-domain bundle identifier in `tauri.conf.json`: `io.github.caanmuce.agentpost`.
   - Pushing a `v*` tag builds all OS targets (Windows, macOS with ad-hoc `codesign`, Linux), computes `SHA256SUMS.txt`, and creates a **Draft** GitHub Release for manual review and publishing.
   - Manual `workflow_dispatch` runs build and upload GitHub Actions workflow artifacts only (no GitHub Release created).

---

## 6. Decisions Made vs. Left to the Builder

### Locked-in Decisions
- Architecture: **Tauri v2** native shell + **PyInstaller `--onefile`** Python sidecar + **upgraded unified FastAPI/Jinja2/HTMX Web UI**.
- Permanent Tauri bundle identifier: `io.github.caanmuce.agentpost`.
- Target platforms: **Windows, macOS (with ad-hoc `codesign`), and Linux** built via GitHub Actions Releases (`.github/workflows/release.yml`): `v*` tags create a **Draft** Release with installers + `SHA256SUMS.txt`; `workflow_dispatch` uploads workflow artifacts only.
- System tray close-to-tray behavior + single-instance lock + process-tree sidecar shutdown (Windows Job Object / POSIX process group + ephemeral `X-AgentPost-Shutdown-Token`).
- Localhost `Host`/`Origin` CSRF & DNS-rebinding protection; no `|safe` in Jinja2; no `shell:allow-execute` in WebView capabilities; `allowed_media_dirs` scoped to MCP tools only.
- Background-thread/subprocess execution with HTMX polling for GUI Playwright login & Google OAuth; Docker headless fallback supporting `token.json` upload for YouTube and Service Account JSON (with folder-sharing reminder) for Drive.
- Timezone precedence: `AGENTPOST_TIMEZONE` > SQLite `settings` > OS timezone > `UTC`.
- Guarded `delete_channel` blocking `uploading`/`scheduled`/`scheduled_remote`/`needs_review`/`paused_quota` and checking shared `credentials_ref` before disk deletion.
- Compact installer strategy: include Playwright Python package + driver data in the desktop sidecar, use system Chrome/Edge fallback + optional on-demand Chromium download from the UI.
- Keep base `pyproject.toml`, CLI, MCP, and slim `Dockerfile` completely unaffected.

### Left to the Builder
- Exact visual styling, SVG icon artwork, and HTMX partial transitions in the dark-theme UI templates.
- Exact PyInstaller hidden-import list refinements discovered during freezing.
- Exact Rust helper structure inside `desktop/src-tauri/src/` and Tauri capability JSON formatting.
