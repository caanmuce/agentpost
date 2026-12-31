# AgentPost

**Self-hosted, open-source (MIT), MCP-first video scheduler and uploader for YouTube (long-form + Shorts) and TikTok.**

Built for creators who publish frequently without monthly SaaS post caps and want either a **zero-terminal Desktop App** or coding agents (**Antigravity**, **Claude Code**, **Claude Desktop**, **OpenAI Codex**) managing their publishing calendar directly via **MCP**.

## Highlights

- **Desktop App (Windows, macOS, Linux)** — Native Tauri v2 app with system tray background scheduling, native OS file pickers, visual channel & login management, and zero Python setup required.
- **Unlimited scheduling** — Self-hosted on your PC or server with SQLite (WAL mode) or PostgreSQL; zero 20-post/month caps.
- **MCP-first** — Model Context Protocol server (`stdio` + Streamable HTTP `/mcp`) with 10 tools for Antigravity, Claude, and Codex.
- **Dual publishing engine** — Official APIs (`youtube_api`, `tiktok_api`) **and** Day-1 Playwright Studio adapters (`youtube_studio_pw`, `tiktok_studio_pw`) reusing system Chrome/Edge or on-demand Chromium.
- **Local & Google Drive assets** — Reads videos, Shorts, thumbnails, and `.srt` captions from local folders or Google Drive with ephemeral temp downloads and guaranteed cleanup.
- **Crash-safe & idempotent** — Persists `remote_video_id` and completed steps before thumbnail/caption calls, recovers stale uploads to `needs_review`, and never double-uploads.
- **100% open core (MIT)** — Optional non-blocking Supporter license that never gates core features.

## Quick Start

### Option 1: Desktop App (No Terminal Required)
Download the latest installer for **Windows** (`.exe`/`.msi`), **macOS** (`.dmg`), or **Linux** (`.AppImage`/`.deb`) from [GitHub Releases](https://github.com/caanmuce/agentpost/releases).

> **Note on unsigned community builds:**
> - **Windows:** Click *More info → Run anyway* if SmartScreen prompts.
> - **macOS:** Drag `AgentPost.app` into `/Applications` and run `xattr -cr /Applications/AgentPost.app` once.
> - **Linux:** `chmod +x AgentPost*.AppImage` (or install `.deb` for a fixed stdio MCP binary path).

### Option 2: Python CLI & Local Web UI
```bash
# Core API-only install
pip install -e .

# With optional Playwright Studio desktop automation
pip install -e ".[playwright]"

# Initialize SQLite DB and launch Web UI + /mcp + background worker
agentpost init
agentpost serve
```
Open `http://127.0.0.1:8765` in your browser to add channels, schedule or import videos, and copy MCP configuration snippets.

### Option 3: Slim Docker (Headless / API-Only)
```bash
cp .env.example .env
# Set AGENTPOST_API_TOKEN in .env before starting
docker compose up -d
```

## Connecting Coding Agents (MCP)

Run over `stdio` (local) or connect to Streamable HTTP (`http://127.0.0.1:8765/mcp`):

- **Antigravity:**
  ```json
  {
    "mcpServers": {
      "agentpost": { "command": "agentpost", "args": ["mcp"] }
    }
  }
  ```
- **Claude Code:** `claude mcp add agentpost -- agentpost mcp`
- **OpenAI Codex:**
  ```toml
  [mcp_servers.agentpost]
  command = "agentpost"
  args = ["mcp"]
  ```

*(Inside the Desktop App, the **Channels & MCP** page automatically shows copyable snippets pointing to the bundled binary or active local port.)*

## Documentation

- [Core v1 Design Document](docs/superpowers/specs/2026-12-31-agentpost-design.md)
- [Desktop App Design Document](docs/superpowers/specs/2026-12-31-desktop-app-design.md)
- [Agent Rules & Instructions](AGENTS.md)

## License

MIT — see [LICENSE](LICENSE).
