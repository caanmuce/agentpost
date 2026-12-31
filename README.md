# AgentPost

**Self-hosted, open-source, MCP-first video scheduler and uploader for YouTube (long-form + Shorts) and TikTok.**

Designed for creators who publish frequently without monthly SaaS caps and want coding agents (**Antigravity**, **Claude Code**, **Claude Desktop**, **OpenAI Codex**) to manage their content calendar directly via **MCP**.

> **Status:** Planning & architecture complete. Implementation begins from [the implementation plan](docs/superpowers/plans/2026-12-31-agentpost-plan.md).

## Highlights

- **Unlimited scheduling** — self-hosted on your PC or server with SQLite (or PostgreSQL), no 20-post/month caps.
- **MCP-first** — native Model Context Protocol server (`stdio` + Streamable HTTP `/mcp`) for Antigravity, Claude, and Codex.
- **Dual publishing engine** — official APIs (`youtube_api`, `tiktok_api`) **and** local Playwright studio adapters (`youtube_studio_pw`, `tiktok_studio_pw`) so you can schedule from Day 1 without waiting for platform audits.
- **Local & Google Drive assets** — reads videos, Shorts, thumbnails, and `.srt` captions from local folders or Google Drive with ephemeral temp downloads.
- **Crash-safe & idempotent** — persists `remote_video_id` before thumbnail/caption steps so retries never create duplicate uploads.
- **100% open core (MIT)** — optional non-blocking Supporter license (VoiceStudio/Immich style) that never gates core features.

## Documentation

- [Design Document](docs/superpowers/specs/2026-12-31-agentpost-design.md)
- [Implementation Plan](docs/superpowers/plans/2026-12-31-agentpost-plan.md)
- [Agent Rules & Instructions](AGENTS.md)

## Quick Start (Next Session)

Open this repository in Antigravity, Claude Code, or Codex and tell your agent:

> "Lee `AGENTS.md`, el diseño en `docs/superpowers/specs/2026-12-31-agentpost-design.md` y ejecuta el plan en `docs/superpowers/plans/2026-12-31-agentpost-plan.md`."

## License

MIT — see [LICENSE](LICENSE).
