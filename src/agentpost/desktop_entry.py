"""Frozen PyInstaller entrypoint for the AgentPost desktop sidecar binary."""

from __future__ import annotations

import multiprocessing


def main() -> None:
    """Initialize freeze_support and dispatch into the AgentPost Typer CLI."""
    multiprocessing.freeze_support()
    from agentpost.cli import app

    app()


if __name__ == "__main__":
    main()
