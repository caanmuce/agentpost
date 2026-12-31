# Contributing to AgentPost

Thank you for your interest in contributing to **AgentPost**! Bug reports, documentation improvements, platform adapter fixes, and pull requests are all welcome.

## Development Setup

1. Fork the repository and create a feature branch from `main`.
2. Install Python `>=3.12` and development dependencies:
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   pip install -e ".[dev,playwright]"
   ```
3. Run the verification suite before opening a pull request:
   ```bash
   pytest -q
   ruff check .
   ```
4. If you modified the Tauri desktop shell under `desktop/src-tauri/`, also verify:
   ```bash
   cargo check --manifest-path desktop/src-tauri/Cargo.toml
   cargo test --manifest-path desktop/src-tauri/Cargo.toml --lib
   ```

## Guidelines

- Follow TDD for behavior changes and never make live YouTube, TikTok, or Google Drive calls in automated tests (mock external boundaries).
- Never commit secrets, OAuth credentials, browser profiles, or personal paths/IDs.
- Keep all timestamps in UTC in storage and convert to explicit IANA timezones only at UI/CLI/importer boundaries.
- Read [AGENTS.md](AGENTS.md) for architecture conventions and non-negotiable safety rules.

## Contributor License Agreement (CLA)

AgentPost is dual-licensed under **GNU AGPL-3.0-only** and an optional commercial license (see [LICENSE-NOTICE.md](LICENSE-NOTICE.md)). To keep dual-licensing legally clear for everyone:

By submitting a pull request, patch, or other contribution ("Contribution") to this repository, you confirm that:
1. You have the right to submit the Contribution under these terms (and, if applicable, have permission from your employer).
2. You grant **Camilo Muñoz** a perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable copyright and patent license to use, reproduce, prepare derivative works of, publicly display, publicly perform, sublicense, distribute, and commercially license your Contribution as part of AgentPost.
3. You retain ownership of the copyright in your Contribution, and your Contribution is provided "AS IS" without warranties.

**Open-Source Commitment (OSI Guarantee):**  
In return, Camilo Muñoz commits that for as long as your Contribution remains in the public AgentPost repository, it will remain available to the public under **`AGPL-3.0-only`** or another **OSI-approved** open-source license.
