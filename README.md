# AgentPost

**Self-hosted, open-source (`AGPL-3.0-only`), MCP-first video scheduler and uploader for YouTube (long-form + Shorts) and TikTok.**

Built for creators who publish frequently without monthly SaaS post caps and want either a **zero-terminal Desktop App** or coding agents (**Antigravity**, **Claude Code**, **Claude Desktop**, **OpenAI Codex**) managing their publishing calendar directly via **MCP**.

![AgentPost Demo](docs/assets/agentpost-demo.gif)

<details>
<summary><strong>More screenshots (Calendar Grid, List View, New Publication, Channels &amp; MCP)</strong></summary>

| Monthly Calendar Grid | Linear-Style List View |
| --- | --- |
| ![Calendar Grid](docs/assets/calendar.png) | ![Calendar List](docs/assets/calendar-list.png) |

| Schedule New Publication | Channels, Quota &amp; MCP |
| --- | --- |
| ![New Publication](docs/assets/schedule-new.png) | ![Channels and MCP](docs/assets/channels-mcp.png) |

</details>

## Highlights

- **Desktop App (Windows, macOS, Linux)** — Native Tauri v2 app with system tray background scheduling, native OS file pickers, visual channel & login management, and zero Python setup required.
- **Unlimited scheduling** — Self-hosted on your PC or server with SQLite (WAL mode) or PostgreSQL; zero 20-post/month caps.
- **MCP-first** — Model Context Protocol server (`stdio` + Streamable HTTP `/mcp`) with 10 tools for Antigravity, Claude, and Codex.
- **Dual publishing engine** — Official APIs (`youtube_api`, `tiktok_api`) **and** Day-1 Playwright Studio adapters (`youtube_studio_pw`, `tiktok_studio_pw`) reusing system Chrome/Edge or on-demand Chromium.
- **Local & Google Drive assets** — Reads videos, Shorts, thumbnails, and `.srt` captions from local folders or Google Drive with ephemeral temp downloads and guaranteed cleanup.
- **Crash-safe & idempotent** — Persists `remote_video_id` and completed steps before thumbnail/caption calls, recovers stale uploads to `needs_review`, and never double-uploads.
- **100% open-source core (`AGPL-3.0-only`)** — Optional commercial licensing for proprietary integrations and non-blocking Supporter conveniences that never gate core features.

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

## Philosophy, Roadmap & Support

- **Open-source self-hosted core (`AGPL-3.0-only`), zero artificial caps:** Unlimited scheduling, channels, MCP tools, CLI, Desktop App, local/Google Drive sources, and all platform adapters are 100% free and open-source — no 20-post monthly paywalls.
- **Signed installers & auto-updates as a community goal:** Code-signing certificates (Apple Developer notarization + Windows EV signing) and automatic desktop updates are funded as a shared community milestone to benefit every user.
- **Optional hosted & Pro sustainability:** Optional hosted services (managed Cloud worker, OAuth relay, encrypted cross-device sync, managed notifications, multi-brand workspaces) and commercial licenses for closed/proprietary integrations may be operated separately to sustain long-term development.
- **Contributing & Brand:** See [CONTRIBUTING.md](CONTRIBUTING.md) (including our OSI-guaranteed CLA) and [TRADEMARK.md](TRADEMARK.md).

## License

Dual-licensed under **GNU AGPL-3.0-only** and an optional commercial license:

- Full license text: [LICENSE](LICENSE) (`AGPL-3.0-only`)
- Human-readable summary, commercial licensing & scope: [LICENSE-NOTICE.md](LICENSE-NOTICE.md)
- Contributor guide & CLA: [CONTRIBUTING.md](CONTRIBUTING.md)
- Trademark policy: [TRADEMARK.md](TRADEMARK.md)
