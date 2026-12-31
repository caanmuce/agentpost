# AgentPost Desktop Application & Cross-Platform Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver an installable, VoiceStudio-style Desktop Application release of AgentPost for Windows, macOS, and Linux using Tauri v2 + a PyInstaller Python sidecar + an upgraded unified FastAPI/Jinja2/HTMX Web UI with zero-terminal onboarding, system tray background scheduling, and automated GitHub Releases.

**Architecture:** Extend the existing Python core and FastAPI/Jinja2/HTMX Web UI so both desktop and Docker/CLI users share one UI and backend; package the Python backend as a `--onefile` PyInstaller sidecar (`agentpost-sidecar-<triple>`) supervised by a lightweight Tauri v2 Rust shell (`desktop/src-tauri/`) with single-instance locking, close-to-tray behavior, native OS file pickers, and OS-level process-tree cleanup; build and release installers for Windows, macOS, and Linux via `.github/workflows/release.yml`.

**Tech Stack:** Python 3.12+, FastAPI, Jinja2, HTMX, SQLAlchemy 2.0, Typer, Playwright (optional extra), PyInstaller (`desktop` extra), Rust + Tauri v2 (`tauri-plugin-single-instance`, `tauri-plugin-dialog`, `tauri-plugin-opener`, `tauri-plugin-shell`), GitHub Actions (`tauri-apps/tauri-action`).

**Spec:** `docs/superpowers/specs/2026-12-31-desktop-app-design.md`

## Global Constraints

- Permanent Tauri bundle identifier: `io.github.caanmuce.agentpost`.
- Target platforms: Windows (`x86_64` NSIS `.exe` + `.msi`), macOS (`aarch64` `.dmg` with ad-hoc `codesign --force --deep --sign -`), Linux (`x86_64` `.AppImage` + `.deb`).
- Timezone resolution precedence: `AGENTPOST_TIMEZONE` env var > SQLite `settings["timezone"]` > OS-detected IANA timezone (desktop mode) > `UTC`.
- Base `pyproject.toml` dependencies and slim `Dockerfile` must remain API-only (no Playwright, PyInstaller, or Rust required for base installs).
- Localhost security when `AGENTPOST_API_TOKEN` is unset: validate `Host` and `Origin`/`Referer` on mutating requests; register `POST /api/desktop/shutdown` ONLY with `--desktop` and require constant-time `X-AgentPost-Shutdown-Token`; never use `|safe` on external/user metadata in Jinja2; never grant `shell:allow-execute` to the WebView in `capabilities/default.json`.
- `AGENTPOST_ALLOWED_MEDIA_DIRS` restricts MCP tools only; local files chosen explicitly via the native Tauri file picker in the Desktop UI are allowed.
- Never leak OAuth tokens, TikTok tokens, or credentials contents/paths in HTML, JSON, or logs.
- All automated Python tests run offline with mocked external APIs/browsers; verification gate before every commit: `pytest -q` and `ruff check .`.

## Review Focus

1. **Cross-origin CSRF / DNS rebinding on localhost desktop mode** — a malicious browser tab sending `POST http://127.0.0.1:8765/publications/new` with `Origin: https://evil.example` or `Host: evil.example:8765` must be rejected with `403` even when `AGENTPOST_API_TOKEN` is unset (tested in Task 2).
2. **Orphaned PyInstaller `--onefile` child process on Quit** — terminating only the parent PID leaves the unpacked Python server running on port 8765; Tauri must use a Windows Job Object / POSIX process group plus authenticated `/api/desktop/shutdown` (tested in Task 2 & Task 7).
3. **Shared `credentials_ref` on channel deletion** — deleting channel A when channel B shares `credentials_ref="shared_yt.json"` must NOT delete `credentials/shared_yt.json` from disk, and deleting any channel with `needs_review` or `paused_quota` publications must raise `ConflictError` (tested in Task 1).
4. **Blocking FastAPI event loop during GUI Playwright login / Google OAuth** — triggering browser login or OAuth from `/channels` must return immediately with a pollable job ID while running on a background thread/subprocess with timeout/cancellation so `/healthz` and the calendar stay responsive (tested in Task 2 & Task 5).
5. **Ephemeral mount & non-8765 port in MCP snippets** — launching from `/tmp/.mount_AgentP...` (AppImage) or `/Volumes/...` (`.dmg`), or binding to a fallback port like `54321`, must display Streamable HTTP snippets with the active port warning instead of broken ephemeral `stdio` paths (tested in Task 5).

---

## File Map

| Task | Files Created / Modified | Responsibility |
|---|---|---|
| 1 | `src/agentpost/resources.py`, `src/agentpost/core/preferences.py`, `src/agentpost/core/publications.py`, `tests/test_preferences_and_channels.py` | Frozen PyInstaller resource paths, SQLite runtime preferences (`timezone`, `playwright_headless`), guarded `delete_channel` with shared-credential check |
| 2 | `src/agentpost/web/auth.py`, `src/agentpost/web/jobs.py`, `src/agentpost/web/app.py`, `tests/test_desktop_security.py` | Localhost `Host`/`Origin` CSRF middleware, `--desktop`-only `/api/desktop/shutdown` with ephemeral token, non-blocking `AuthJobRegistry` |
| 3 | `src/agentpost/adapters/youtube_pw.py`, `src/agentpost/adapters/tiktok_pw.py`, `tests/test_adapters_pw.py` | System Chrome/Edge fallback detection, GUI browser login without terminal `input()`, on-demand Chromium install helper |
| 4 | `src/agentpost/web/app.py`, `src/agentpost/web/templates/base.html`, `calendar.html`, `publication_new.html`, `import.html`, `tests/test_web_desktop_ui.py` | Onboarding card, Worker Status Bar (`Run Queue Now`), visual New Publication form + Tauri picker bridge, visual Schedule Importer with dry-run preview |
| 5 | `src/agentpost/web/app.py`, `src/agentpost/web/templates/channels.html`, `tests/test_web_desktop_ui.py` | Visual channel add/delete, connected badges, local-gated Playwright/OAuth jobs + Docker `token.json`/Service Account fallbacks, preferences form, smart MCP snippets |
| 6 | `pyproject.toml`, `src/agentpost/cli.py`, `src/agentpost/desktop_entry.py`, `packaging/build_sidecar.py`, `tests/test_desktop_packaging.py` | `desktop` optional extra, `--desktop` CLI flag, `freeze_support()` sidecar entrypoint, PyInstaller build script bundling templates/migrations/Playwright driver |
| 7 | `desktop/package.json`, `desktop/ui/splash.html`, `desktop/src-tauri/**` | Tauri v2 native shell: single-instance, port selection, process-tree management (Job Object / process group), system tray, scoped capabilities (no `shell:allow-execute`) |
| 8 | `.github/workflows/release.yml`, `README.md`, `.env.example` | Cross-platform Draft Release workflow (Windows/macOS ad-hoc `codesign`/Linux + `SHA256SUMS.txt`), updated docs & env reference |

---

### Task 1: Frozen Resource Resolver, Runtime Preferences & Guarded `delete_channel`

**Files:**
- Create: `src/agentpost/resources.py`
- Create: `src/agentpost/core/preferences.py`
- Modify: `src/agentpost/core/publications.py`
- Test: `tests/test_preferences_and_channels.py`

**Interfaces:**
- Consumes: `Settings` from `agentpost.config`; `Channel`, `Publication`, `Setting` from `agentpost.db.models`
- Produces:
  - `get_templates_dir() -> Path`, `get_alembic_ini_path() -> Path` in `agentpost.resources`
  - `RuntimePreferences(timezone: str, playwright_headless: bool, timezone_source: str)`
  - `PreferencesService(settings: Settings, session_factory)` with `get_effective() -> RuntimePreferences`, `update(*, timezone: str | None = None, playwright_headless: bool | None = None) -> RuntimePreferences`
  - `PublicationService.delete_channel(slug: str, *, credentials_dir: Path | None = None, profiles_dir: Path | None = None) -> None`

- [ ] **Step 1: Write failing tests in `tests/test_preferences_and_channels.py`**

```python
def test_timezone_precedence_env_over_sqlite_over_os_over_utc(tmp_path, monkeypatch):
    # 1. No env, no SQLite, no OS tz -> falls back to "UTC"
    # 2. OS tz detected ("Europe/Madrid") -> returns "Europe/Madrid"
    # 3. SQLite settings["timezone"] = "America/Mexico_City" -> overrides OS tz
    # 4. Explicit AGENTPOST_TIMEZONE="Asia/Tokyo" -> overrides SQLite

def test_preferences_update_rejects_invalid_iana_timezone(tmp_path):
    # Raises ValidationError for "Mars/Olympus"

def test_delete_channel_blocks_active_needs_review_and_paused_quota(tmp_path):
    # Review Focus #3: uploading, scheduled, scheduled_remote, needs_review, paused_quota all raise ConflictError

def test_delete_channel_cleans_profile_and_preserves_shared_credentials_ref(tmp_path):
    # Review Focus #3: ch1 & ch2 share "shared_yt.json"; deleting ch1 removes profiles/ch1/ but keeps credentials/shared_yt.json;
    # deleting ch2 afterwards removes both profiles/ch2/ and credentials/shared_yt.json.

def test_resources_resolve_meipass_when_frozen(tmp_path, monkeypatch):
    # monkeypatch sys._MEIPASS -> get_templates_dir() points inside _MEIPASS
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_preferences_and_channels.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement `resources.py`, `preferences.py`, and `PublicationService.delete_channel`**

In `preferences.py`, detect explicit `AGENTPOST_TIMEZONE` presence via `os.environ.get("AGENTPOST_TIMEZONE")` and inject an optional `os_tz_detector` callable for deterministic testing; default fallback is `"UTC"`. In `publications.py`, define `CHANNEL_DELETE_BLOCKING_STATUSES = frozenset({"uploading", "scheduled", "scheduled_remote", "needs_review", "paused_quota"})`; delete `profiles_dir / slug` via `shutil.rmtree(..., ignore_errors=True)` and unlink `credentials_dir / credentials_ref` only when no remaining `Channel` references that same `credentials_ref`.

- [ ] **Step 4: Run tests and lint**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/resources.py src/agentpost/core/preferences.py src/agentpost/core/publications.py tests/test_preferences_and_channels.py
git commit -m "feat: add frozen resource resolver, SQLite preferences, and guarded delete_channel"
```

---

### Task 2: Localhost CSRF/DNS-Rebinding Middleware, Desktop Shutdown Endpoint & Background Auth Job Registry

**Files:**
- Modify: `src/agentpost/web/auth.py`
- Create: `src/agentpost/web/jobs.py`
- Modify: `src/agentpost/web/app.py`
- Test: `tests/test_desktop_security.py`

**Interfaces:**
- Consumes: `Settings` from `agentpost.config`; `is_loopback_host` from `agentpost.web.auth`
- Produces:
  - `LocalhostSecurityMiddleware` in `agentpost.web.auth` (rejects non-loopback `Host` and cross-origin `Origin`/`Referer` on mutating requests when `api_token` is unset)
  - `AuthJob(id: str, kind: str, status: Literal["running", "succeeded", "failed", "canceled"], message: str)`
  - `AuthJobRegistry(default_timeout_seconds: float = 300.0)` with `start(kind, target_fn) -> AuthJob`, `get(job_id) -> AuthJob | None`, `cancel(job_id) -> bool`
  - `create_app(settings: Settings, *, start_worker: bool = True, desktop_mode: bool = False, shutdown_token: str | None = None, on_shutdown_request: Callable[[], None] | None = None) -> FastAPI`

- [ ] **Step 1: Write failing tests in `tests/test_desktop_security.py`**

```python
def test_localhost_middleware_blocks_dns_rebinding_host_and_cross_origin_post(tmp_path):
    # Review Focus #1:
    # GET / with Host: evil.example:8765 -> 403
    # POST /settings/license with Host: 127.0.0.1:8765 and Origin: https://evil.example -> 403
    # POST /settings/license with Host: 127.0.0.1:8765 and Origin: http://127.0.0.1:8765 -> 303 (allowed)

def test_desktop_shutdown_endpoint_absent_without_desktop_mode(tmp_path):
    # POST /api/desktop/shutdown when desktop_mode=False -> 404

def test_desktop_shutdown_endpoint_requires_ephemeral_token(tmp_path):
    # Review Focus #2:
    # desktop_mode=True, shutdown_token="EPHEM_TOK"
    # Missing/wrong X-AgentPost-Shutdown-Token -> 401
    # Matching X-AgentPost-Shutdown-Token -> 200 and invokes on_shutdown_request

def test_auth_job_registry_runs_outside_event_loop_and_supports_timeout_and_cancel():
    # Review Focus #4: start() returns immediately with status="running", transitions to "succeeded" or "failed"/"canceled"
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_desktop_security.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `LocalhostSecurityMiddleware`, `AuthJobRegistry`, and conditional `/api/desktop/shutdown`**

In `web/auth.py`, parse hostnames cleanly (strip port, support `[::1]` and FastAPI `testserver` only when `request.client` is testclient or allow `testserver` strictly when host is loopback/testserver? Better: allow `127.0.0.1`, `localhost`, `::1`, and `testserver` — Starlette's `TestClient` default host — while rejecting any external domain like `evil.example`). Use `hmac.compare_digest` for `X-AgentPost-Shutdown-Token`. In `web/jobs.py`, execute `target_fn(cancel_event)` in a daemon `threading.Thread` with a watchdog timer so FastAPI's `asyncio` loop is never blocked.

- [ ] **Step 4: Run tests and lint**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/web/auth.py src/agentpost/web/jobs.py src/agentpost/web/app.py tests/test_desktop_security.py
git commit -m "feat: add localhost CSRF/Host guard, desktop shutdown endpoint, and AuthJobRegistry"
```

---

### Task 3: Playwright System Browser Fallback & Non-Blocking GUI Login Helper

**Files:**
- Modify: `src/agentpost/adapters/youtube_pw.py`
- Modify: `src/agentpost/adapters/tiktok_pw.py`
- Test: `tests/test_adapters_pw.py`

**Interfaces:**
- Consumes: `Settings` from `agentpost.config`
- Produces:
  - `BrowserReadiness(available: bool, channel: str | None, source: str, message: str)`
  - `detect_playwright_browser_channel() -> BrowserReadiness`
  - `open_gui_login_session(platform: str, profile_dir: Path, *, cancel_event: threading.Event | None = None, playwright_factory=None) -> None`
  - `install_playwright_chromium() -> None`

- [ ] **Step 1: Write failing tests in `tests/test_adapters_pw.py`**

```python
def test_detect_playwright_browser_falls_back_to_system_chrome_or_edge(monkeypatch):
    # When managed chromium missing and shutil.which finds google-chrome -> channel="chrome", available=True

def test_open_gui_login_session_waits_for_browser_close_without_stdin_input(tmp_path, monkeypatch):
    # Monkeypatch builtins.input to raise AssertionError; verify open_gui_login_session completes cleanly on page/context close or cancel_event
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_adapters_pw.py -v`
Expected: FAIL

- [ ] **Step 3: Implement browser detection, `open_gui_login_session`, and `install_playwright_chromium` in `youtube_pw.py` and pass detected `channel` in both Playwright adapters**

Pass `channel=readiness.channel` to `launch_persistent_context(...)` when using system Chrome/Edge; in `open_gui_login_session`, poll `context.pages` / `cancel_event` until the user closes the window or cancels (zero `input()` calls).

- [ ] **Step 4: Run tests and lint**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/adapters/youtube_pw.py src/agentpost/adapters/tiktok_pw.py tests/test_adapters_pw.py
git commit -m "feat: add system Chrome/Edge fallback and GUI Playwright login session"
```

---

### Task 4: Visual Web UI — Onboarding, Worker Control Bar, New Publication & Visual Schedule Importer

**Files:**
- Modify: `src/agentpost/web/app.py`
- Modify: `src/agentpost/web/templates/base.html`
- Modify: `src/agentpost/web/templates/calendar.html`
- Create: `src/agentpost/web/templates/publication_new.html`
- Create: `src/agentpost/web/templates/import.html`
- Test: `tests/test_web_desktop_ui.py`

**Interfaces:**
- Consumes: `PublicationService`, `ScheduleImporter`, `WorkerRunner`, `PreferencesService`, `get_templates_dir`
- Produces:
  - `POST /worker/run-now` (supports `dry_run` query/form flag)
  - `GET /publications/new`, `POST /publications/new`
  - `GET /import`, `POST /import` (dry-run preview & commit, cleans temp upload in `finally`)
  - Desktop native file/folder picker JS helper in `base.html` (active only when `window.__TAURI__` is present)

- [ ] **Step 1: Write failing tests in `tests/test_web_desktop_ui.py`**

```python
def test_calendar_shows_onboarding_when_no_channels_and_worker_bar(tmp_path):
    # GET / with 0 channels contains "Get Started" and "Run Queue Now"

def test_worker_run_now_endpoint_executes_dry_run_and_returns_summary(tmp_path):
    # POST /worker/run-now?dry_run=1 -> redirects/renders summary counts

def test_new_publication_form_creates_publication_even_outside_mcp_allowed_media_dirs(tmp_path):
    # Settings(allowed_media_dirs=[tmp_path / "mcp_only"])
    # POST /publications/new with video_source inside tmp_path / "picked_by_user/ep.mp4" -> succeeds (303 -> /publications/{id})
    # Verify XSS payload in title is HTML-escaped (no |safe)

def test_visual_import_dry_run_and_commit_cleans_temp_file(tmp_path):
    # POST /import with uploaded JSON schedule dry_run=true -> preview counts, 0 DB rows
    # POST /import with dry_run=false -> creates DB row
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_web_desktop_ui.py -v`
Expected: FAIL (`404 Not Found`)

- [ ] **Step 3: Implement routes in `web/app.py` (using `get_templates_dir()`) and templates `base.html`, `calendar.html`, `publication_new.html`, `import.html`**

Ensure zero `|safe` filters anywhere in templates. Use `PreferencesService` for display timezone across views. Clean up uploaded temp files in `try/finally`.

- [ ] **Step 4: Run tests and lint**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/web tests/test_web_desktop_ui.py
git commit -m "feat: add visual onboarding, worker controls, new publication form, and schedule importer UI"
```

---

### Task 5: Visual Web UI — Channel Add/Delete, Visual Auth, Drive Setup, Preferences & Smart MCP Snippets

**Files:**
- Modify: `src/agentpost/web/app.py`
- Modify: `src/agentpost/web/templates/channels.html`
- Test: `tests/test_web_desktop_ui.py`

**Interfaces:**
- Consumes: `PublicationService.delete_channel`, `AuthJobRegistry`, `PreferencesService`, `detect_playwright_browser_channel`, `open_gui_login_session`, `install_playwright_chromium`
- Produces:
  - `POST /channels/add`, `POST /channels/{slug}/delete`
  - `POST /channels/{slug}/auth/playwright`, `POST /channels/{slug}/auth/youtube`, `POST /channels/{slug}/auth/youtube-token` (Docker headless `token.json` upload), `POST /channels/{slug}/auth/tiktok`
  - `POST /auth/drive` (Service Account JSON with `client_email` sharing reminder, or local OAuth)
  - `POST /setup/playwright-install`, `GET /jobs/{job_id}`, `POST /jobs/{job_id}/cancel`
  - `POST /settings/preferences`

- [ ] **Step 1: Write failing tests in `tests/test_web_desktop_ui.py`**

```python
def test_channel_add_tiktok_auth_and_guarded_delete_via_ui(tmp_path):
    # POST /channels/add -> creates channel; POST /channels/{slug}/auth/tiktok -> saves 0600 file and shows Connected without leaking token;
    # POST /channels/{slug}/delete -> deletes cleanly when no active publications exist

def test_local_only_auth_endpoints_return_400_when_bound_remotely_and_docker_token_upload_works(tmp_path):
    # Settings(host="0.0.0.0", api_token="TOK")
    # POST /channels/yt/auth/playwright -> 400
    # POST /channels/yt/auth/youtube-token (uploading valid JSON) -> 303 and saves 0600 token
    # POST /auth/drive (uploading service_account JSON) -> 303 and shows client_email sharing reminder

def test_mcp_snippets_adapt_for_desktop_ephemeral_mount_and_non_default_port(tmp_path, monkeypatch):
    # Review Focus #5:
    # 1. Fixed desktop path -> stdio snippet references AGENTPOST_SIDECAR_PATH
    # 2. /tmp/.mount_AgentPost/usr/bin/agentpost-sidecar -> Streamable HTTP snippet + AppImage note
    # 3. port=54321 -> displays non-default port notice with http://127.0.0.1:54321/mcp

def test_preferences_form_updates_sqlite_timezone_and_headless(tmp_path):
    # POST /settings/preferences -> persists timezone="Europe/Madrid" & playwright_headless=true
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_web_desktop_ui.py -v`
Expected: FAIL

- [ ] **Step 3: Implement channel, auth, job-polling, preferences, and smart MCP snippet logic in `web/app.py` and `channels.html`**

Gate local-only endpoints with `is_local_gui = desktop_mode or is_loopback_host(settings.host)`. Never echo uploaded tokens or file paths into HTML responses.

- [ ] **Step 4: Run tests and lint**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/agentpost/web/app.py src/agentpost/web/templates/channels.html tests/test_web_desktop_ui.py
git commit -m "feat: add visual channel management, async browser auth, Docker fallbacks, and smart MCP snippets"
```

---

### Task 6: Frozen Sidecar Entrypoint & PyInstaller Build Script

**Files:**
- Modify: `pyproject.toml`
- Modify: `src/agentpost/cli.py`
- Create: `src/agentpost/desktop_entry.py`
- Create: `packaging/build_sidecar.py`
- Test: `tests/test_desktop_packaging.py`

**Interfaces:**
- Consumes: `cli.app`, `web.app.create_app`, `mcp_server.run_stdio_mcp`
- Produces:
  - Optional extra `desktop = ["pyinstaller>=6.10.0"]` in `pyproject.toml`
  - `agentpost serve --desktop` flag reading `AGENTPOST_DESKTOP_SHUTDOWN_TOKEN` and triggering graceful `uvicorn.Server.should_exit = True` on `/api/desktop/shutdown`
  - `src/agentpost/desktop_entry.py` calling `multiprocessing.freeze_support()`
  - `packaging/build_sidecar.py` with `detect_rust_target_triple() -> str`, `build_pyinstaller_args(...) -> list[str]` (including `--onefile`, `--collect-data playwright`, templates, `alembic.ini`, migrations, and hidden imports)

- [ ] **Step 1: Write failing tests in `tests/test_desktop_packaging.py`**

```python
def test_build_pyinstaller_args_includes_templates_migrations_and_playwright_data():
    # Verifies --onefile, --collect-data playwright, templates, migrations, hidden imports, and target triple filename

def test_desktop_entry_calls_freeze_support_and_dispatches_cli(monkeypatch):
    # Verifies multiprocessing.freeze_support() is invoked before cli.app()
```

- [ ] **Step 2: Run tests to verify failure**

Run: `.venv/bin/pytest tests/test_desktop_packaging.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `desktop_entry.py`, `packaging/build_sidecar.py`, `--desktop` in `cli.py`, and `desktop` extra in `pyproject.toml`**

In `cli.py`'s `cmd_serve`, instantiate `uvicorn.Server(uvicorn.Config(...))` directly when `--desktop` is set so `on_shutdown_request` cleanly sets `server.should_exit = True` without killing active SQLite transactions mid-commit.

- [ ] **Step 4: Run tests and lint**

Run: `.venv/bin/pytest -q && .venv/bin/ruff check .`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml src/agentpost/cli.py src/agentpost/desktop_entry.py packaging/build_sidecar.py tests/test_desktop_packaging.py
git commit -m "feat: add frozen sidecar entrypoint, --desktop server mode, and PyInstaller build script"
```

---

### Task 7: Tauri v2 Native Shell (`desktop/`) with System Tray & Process-Tree Cleanup

**Files:**
- Create: `desktop/package.json`
- Create: `desktop/ui/splash.html`
- Create: `desktop/src-tauri/Cargo.toml`
- Create: `desktop/src-tauri/build.rs`
- Create: `desktop/src-tauri/tauri.conf.json`
- Create: `desktop/src-tauri/capabilities/default.json`
- Create: `desktop/src-tauri/icons/` (generated valid PNG/ICO/ICNS icon set)
- Create: `desktop/src-tauri/src/main.rs`
- Create: `desktop/src-tauri/src/process.rs` (Windows Job Object + POSIX `setpgid`/`killpg` process-tree helper)
- Create: `desktop/src-tauri/src/lib.rs` (single-instance, port selection, shutdown token generation, sidecar lifecycle, `/healthz` poll, close-to-tray + tray menu)

**Interfaces:**
- Consumes: Sidecar executable `binaries/agentpost-sidecar-<triple>[.exe]`, `/healthz`, `POST /api/desktop/shutdown` (`X-AgentPost-Shutdown-Token`), `POST /worker/run-now`
- Produces: Tauri v2 desktop binary (`io.github.caanmuce.agentpost`) with Rust unit tests for port selection, shutdown token generation, and process-tree termination helpers.

- [ ] **Step 1: Scaffold `desktop/` config, splash screen, icons, and capabilities**

Configure `tauri.conf.json` with `"identifier": "io.github.caanmuce.agentpost"`, `"externalBin": ["binaries/agentpost-sidecar"]`, `"withGlobalTauri": true`. In `capabilities/default.json`, grant ONLY `core:default`, `dialog:allow-open`, `opener:allow-open-path`, scoped to `http://127.0.0.1:*` — explicitly omitting `shell:allow-execute`.

- [ ] **Step 2: Write Rust unit tests in `desktop/src-tauri/src/process.rs` and `lib.rs`**

Cover:
- `pick_available_port` prefers `8765` when free and falls back to an ephemeral port when bound.
- `generate_shutdown_token` produces a >= 32-char hex/alphanumeric token.
- `SidecarGuard` spawns a subprocess in its own process group (POSIX) / Job Object (Windows) and cleanly terminates both parent and child processes on drop/shutdown *(Review Focus #2)*.

- [ ] **Step 3: Implement `process.rs`, `lib.rs`, and `main.rs`**

Implement close-to-tray (`WindowEvent::CloseRequested` → `window.hide()`), Tray menu (*Open AgentPost*, *Run Queue Now*, *Open Data Folder*, *Quit AgentPost*), `/healthz` polling with 30s timeout and clear error state in `splash.html`, and graceful `POST /api/desktop/shutdown` + `SidecarGuard::kill_tree()` on Quit.

- [ ] **Step 4: Verify Rust tests / syntax and Python suite**

Run: `cargo test --manifest-path desktop/src-tauri/Cargo.toml --lib` (or `cargo check` if Linux WebKitGTK system headers are absent on devbox — verify pure Rust modules with unit tests!) and `.venv/bin/pytest -q && .venv/bin/ruff check .`.

- [ ] **Step 5: Commit**

```bash
git add desktop/
git commit -m "feat: add Tauri v2 desktop shell with system tray and process-tree sidecar supervision"
```

---

### Task 8: GitHub Actions Release Workflow & Documentation Update

**Files:**
- Create: `.github/workflows/release.yml`
- Modify: `README.md`
- Modify: `.env.example`

**Interfaces:**
- Consumes: `packaging/build_sidecar.py`, `desktop/src-tauri/tauri.conf.json`
- Produces: Automated multi-OS GitHub Release workflow (Windows `.exe`/`.msi`, macOS arm64 `.dmg` with ad-hoc `codesign`, Linux `.AppImage`/`.deb`, `SHA256SUMS.txt` in a **Draft** Release on `v*` tags; artifacts-only on `workflow_dispatch`) and up-to-date `README.md` & `.env.example`.

- [ ] **Step 1: Create `.github/workflows/release.yml`**

Include:
- Matrix: `windows-latest`, `macos-latest` (arm64), `ubuntu-22.04` (installing WebKitGTK / `libayatana-appindicator3-dev` / `librsvg2-dev`).
- Sidecar build (`pip install ".[playwright,desktop]"` + `python packaging/build_sidecar.py`) + smoke test (`--help`, binary size & cold-start timing log, `/healthz` check).
- Ad-hoc `codesign --force --deep --sign -` on macOS `.app` bundle when `APPLE_SIGNING_IDENTITY` is unset.
- `tauri-apps/tauri-action` producing installers.
- Separate `publish-draft-release` job running ONLY on `startsWith(github.ref, 'refs/tags/v')`: downloads all OS artifacts, generates `SHA256SUMS.txt`, creates/updates a **Draft** GitHub Release with unsigned-binary guidance for Windows SmartScreen & macOS Gatekeeper.

- [ ] **Step 2: Update `README.md` and `.env.example`**

Update `README.md` with Desktop Download instructions, CLI/Docker quickstart, MCP setup, and unsigned-binary notes. Document all v1 + desktop env vars in `.env.example`.

- [ ] **Step 3: Verify full test suite, lint, and Alembic clean migration**

Run:
```bash
.venv/bin/pytest -q && .venv/bin/ruff check . && TMP_DB="$(mktemp --suffix=.db)" && AGENTPOST_DATABASE_URL="sqlite:///${TMP_DB}" .venv/bin/alembic upgrade head && rm -f "${TMP_DB}"
```
Expected: All tests PASS, 0 ruff errors, Alembic migration clean.

- [ ] **Step 4: Commit**

```bash
git add .github/workflows/release.yml README.md .env.example
git commit -m "chore: add cross-platform desktop GitHub Release workflow and update docs"
```
