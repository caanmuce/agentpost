# Changelog

All notable changes to **AgentPost** are documented in this file.
When a `v*` tag is pushed, `.github/workflows/release.yml` automatically embeds the matching section below (if present) together with GitHub's generated pull request list and full comparison link.

## [v0.3.2] - 2027-01-02

### Security
- Hardened MCP path sandboxing (`AUD-01`, `AUD-02`): normalized percent-encoded `file://` URIs and Windows `file:///C:/...` paths, rejected remote `file://` hosts, strictly validated Google Drive URLs, blocked `settings.data_dir` (DB, credentials, profiles), and validated embedded asset paths during `import_schedule` and `validate_publication`.
- Hardened Web UI CSRF, OAuth, XSS, and path checks (`AUD-05`–`AUD-08`): enforced exact `scheme+host+port` `Origin`/`Referer` and `Sec-Fetch-Site` checks, added HMAC `_csrf_token` validation on HTML forms, enforced constant-time OAuth `state` verification and Google URI allowlists, validated channel `slug` and `credentials_ref` with `is_relative_to()`, removed inline `onsubmit="return confirm(...)"` JS interpolation, and hardened `/publications/{id}/thumbnail` and `LocalFileSource`.
- Scoped `permissions: contents: write` in `.github/workflows/release.yml` exclusively to `publish-draft-release` and fixed the CLA link in `.github/pull_request_template.md` (`AUD-22`).

### Fixed
- Enforced `next_retry_at` in the atomic worker claim, reloaded fresh row state after claim, serialized in-process `run_once()`, and ensured `dry_run=True` errors never mutate publication rows (`AUD-03`, `AUD-10`).
- Loaded `splash.html` in Tauri's initial window (`AUD-04`) and auto-stamped legacy `init_db()` databases before Alembic upgrades, escaping `%` and expanding `~` in SQLite URLs (`AUD-09`).
- Escaped Windows paths in MCP config snippets (`|tojson` / safe CLI quoting), detected `/AppTranslocation/` and non-`/tmp` `.mount_` ephemeral mounts, and declared `tzdata` for `win32` (`AUD-13`).
- Propagated `--host`/`--port` in `agentpost serve`, exempted `/api/desktop/shutdown` from `TokenAuthMiddleware`, and ignored inherited or `.env` `AGENTPOST_API_TOKEN` in loopback `--desktop` mode (`AUD-14`).
- Fixed offline job polling on `outerHTML` swaps and aligned `GET /jobs/{id}` with `.notice` styling (`AUD-16`).

## [v0.3.1] - 2027-01-02

### Changed
- Refined the offline Studio Graphite desktop UI with improved navigation, calendar interactions, and live upload preview for YouTube (Long / Shorts) and TikTok.

## [v0.3.0] - 2027-01-01

### Changed
- Redesigned the offline Desktop & Web UI with a Studio Graphite aesthetic, responsive sidebar shell, visual monthly/weekly calendar grid, and improved Channels & MCP settings layout.
- Refreshed README screenshots and demo media.

## [v0.2.0] - 2026-12-31

### Added
- Native cross-platform desktop installers (Tauri v2 + bundled Python sidecar) for Windows (`.exe`, `.msi`), macOS Apple Silicon (`.dmg`), and Linux (`.deb`, `.AppImage`) with `SHA256SUMS.txt`.
- Adopted `AGPL-3.0-only` licensing with `LICENSE-NOTICE.md`, `CONTRIBUTING.md` (CLA), and `TRADEMARK.md`.
