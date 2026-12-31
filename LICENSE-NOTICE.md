# AgentPost License Notice

- **Abbreviation:** `AGPL-3.0-only`
- **Notice:** `Copyright (c) 2026-present Camilo Muñoz and AgentPost contributors.`

## Open-Source License (`AGPL-3.0-only`)

AgentPost is free and open-source software licensed under the **GNU Affero General Public License v3.0 only (`AGPL-3.0-only`)**.

In plain English:
- **Free to use, modify, and redistribute:** You may run, study, modify, and redistribute AgentPost for personal, internal, or commercial purposes — including managing monetized YouTube/TikTok channels or running it internally for clients/agencies — at no cost under `AGPL-3.0-only`.
- **Network copyleft (AGPL Section 13):** If you modify AgentPost and allow third parties to interact with your modified version remotely over a network (for example, as a hosted SaaS or managed web service), you must offer the complete corresponding source code of your modified version to those users under `AGPL-3.0-only`.

## Commercial Licensing & Pro

A paid **commercial license** is available for organizations that wish to embed, integrate, or distribute AgentPost inside closed-source or proprietary products or hosted services without the copyleft obligations of `AGPL-3.0-only`.

Separately, AgentPost also supports optional, non-blocking Supporter/Pro conveniences (`AGENTPOST_LICENSE_KEY`) that never paywall or cap core self-hosted scheduling, MCP, CLI, or platform adapters.

For commercial licensing inquiries, please reach out via GitHub (`@caanmuce`) or open a topic in GitHub Discussions at <https://github.com/caanmuce/agentpost>.

## Contributors & CLA

Contributions submitted to the public AgentPost repository are governed by the lightweight **Contributor License Agreement (CLA)** in [CONTRIBUTING.md](CONTRIBUTING.md). While a contribution remains in the public repository, AgentPost commits to keeping it available under `AGPL-3.0-only` or another OSI-approved open-source license.

## Scope

This license applies to the AgentPost source code and project files maintained in this repository, including:
- `src/agentpost/`
- `desktop/`
- `packaging/`
- `.github/`
- `tests/`

The following items retain their own respective licenses and ownership:
- Third-party Python, Rust, and Node.js dependencies listed in `pyproject.toml`, `desktop/src-tauri/Cargo.lock`, and `desktop/package.json`
- The PyInstaller runtime bundle and its bundled third-party notices
- Playwright browser binaries and system browsers (Chrome/Edge/Chromium)
- All user-owned videos, thumbnails, captions, metadata, schedules, and credentials

## Reference

- Full official license text: [LICENSE](LICENSE) (<https://www.gnu.org/licenses/agpl-3.0.txt>)
- Trademark policy: [TRADEMARK.md](TRADEMARK.md)
- Contributing & CLA: [CONTRIBUTING.md](CONTRIBUTING.md)

> **Why are `LICENSE` and `LICENSE-NOTICE.md` separate files?**  
> `LICENSE` contains the verbatim, unmodified text of GNU AGPL-3.0 so that GitHub and automated SPDX license scanners cleanly detect the repository as `AGPL-3.0-only` rather than `Other` / `NOASSERTION`. Human-readable notices, dual-licensing details, and scope clarifications live here in `LICENSE-NOTICE.md`.
