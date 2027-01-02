from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import typer
from rich.console import Console
from rich.table import Table

from agentpost.adapters.registry import build_default_adapter_registry
from agentpost.adapters.youtube_api import YOUTUBE_UPLOAD_SCOPES
from agentpost.adapters.youtube_pw import open_login_session
from agentpost.config import Settings, get_settings, set_secure_file_permissions
from agentpost.core.errors import AgentPostError
from agentpost.core.importers import ScheduleImporter
from agentpost.core.publications import PublicationService
from agentpost.core.quota import QuotaTracker, utc_day_key
from agentpost.core.validation import validate_publication_metadata
from agentpost.db.engine import create_db_engine, init_db, make_session_factory, run_migrations
from agentpost.mcp_server import run_stdio_mcp
from agentpost.sources.gdrive import DRIVE_READONLY_SCOPES
from agentpost.sources.registry import build_default_resolver
from agentpost.worker.runner import WorkerRunner

app = typer.Typer(help="AgentPost — Self-hosted, MCP-first video scheduler and uploader.")
channel_app = typer.Typer(help="Manage YouTube and TikTok channels.")
auth_app = typer.Typer(help="Authenticate external asset sources (Google Drive).")
app.add_typer(channel_app, name="channel")
app.add_typer(auth_app, name="auth")

console = Console()


def _bootstrap(settings: Settings | None = None):
    cfg = settings or get_settings()
    cfg.ensure_dirs()
    if ":memory:" in cfg.database_url:
        engine = create_db_engine(cfg.database_url)
        init_db(engine)
    else:
        run_migrations(cfg.database_url)
        engine = create_db_engine(cfg.database_url)
    sf = make_session_factory(engine)
    return cfg, sf


def _run_google_oauth(client_secrets: Path, scopes: list[str], *, no_browser: bool) -> str:
    if not client_secrets.is_file():
        raise typer.BadParameter(f"Client secrets file not found: {client_secrets}")
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), scopes)
    if no_browser:
        console.print(
            "[yellow]Running OAuth flow without auto-launching a browser. "
            "Open the printed URL manually to authorize.[/yellow]"
        )
    creds = flow.run_local_server(port=0, open_browser=not no_browser)
    return str(creds.to_json())


def _warn_if_non_posix_permissions() -> None:
    if os.name != "posix":
        console.print(
            "[yellow]Note: POSIX 0600 permissions are not enforced on non-POSIX OSes; "
            "ensure your user-profile directory ACLs restrict access.[/yellow]"
        )


@app.command("init")
def cmd_init() -> None:
    """Initialize data directory, credentials/profiles folders, and SQLite database."""
    cfg, _ = _bootstrap()
    console.print(f"[green]Initialized AgentPost[/green] at {cfg.data_dir}")
    console.print(f"Database: {cfg.database_url}")


@channel_app.command("add")
def cmd_channel_add(
    slug: str = typer.Option(..., "--slug", help="Unique channel slug (e.g. my-channel-yt)"),
    platform: Literal["youtube", "tiktok"] = typer.Option(..., "--platform"),
    mode: Literal["api", "playwright"] = typer.Option("api", "--mode"),
    name: str = typer.Option(..., "--name", help="Display name"),
    credentials_ref: str = typer.Option("", "--credentials-ref"),
    daily_quota_limit: int | None = typer.Option(None, "--daily-quota-limit"),
    publish_mode: str | None = typer.Option(
        None, "--publish-mode", help="TikTok API mode: inbox or direct"
    ),
) -> None:
    """Register a YouTube or TikTok channel."""
    _, sf = _bootstrap()
    svc = PublicationService(sf)
    ref = credentials_ref or (f"{slug}.json" if mode == "api" else slug)
    config = {"publish_mode": publish_mode} if publish_mode else {}
    try:
        ch = svc.create_channel(
            slug=slug,
            platform=platform,
            adapter_mode=mode,
            display_name=name,
            credentials_ref=ref,
            daily_quota_limit=daily_quota_limit,
            config=config,
        )
    except AgentPostError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    console.print(
        f"[green]Channel created:[/green] {ch.slug} ({ch.platform}/{ch.adapter_mode})"
    )


@channel_app.command("list")
def cmd_channel_list() -> None:
    """List configured channels and daily quota usage."""
    _, sf = _bootstrap()
    svc = PublicationService(sf)
    quota = QuotaTracker(sf)
    day = utc_day_key()
    channels = svc.list_channels()

    table = Table(title="AgentPost Channels")
    table.add_column("Slug", style="cyan")
    table.add_column("Platform")
    table.add_column("Mode")
    table.add_column("Display Name")
    table.add_column("Quota Used / Limit")

    for ch in channels:
        used = quota.get_used(ch.id, day_utc=day)
        limit_str = str(ch.daily_quota_limit) if ch.daily_quota_limit is not None else "unlimited"
        table.add_row(
            ch.slug, ch.platform, ch.adapter_mode, ch.display_name, f"{used} / {limit_str}"
        )

    console.print(table)


@channel_app.command("auth")
def cmd_channel_auth(
    slug: str = typer.Argument(..., help="Channel slug to authenticate"),
    client_secrets: Path | None = typer.Option(
        None, "--client-secrets", help="Path to Google OAuth client_secret.json (YouTube API)"
    ),
    no_browser: bool = typer.Option(
        False, "--no-browser", help="Do not auto-open a browser during Google OAuth"
    ),
    token_stdin: bool = typer.Option(
        False, "--token-stdin", help="Read TikTok API access token from stdin"
    ),
) -> None:
    """Authenticate a channel (OAuth flow, hidden token prompt/stdin/env, or Playwright login)."""
    cfg, sf = _bootstrap()
    svc = PublicationService(sf)
    try:
        ch = svc.get_channel_by_slug(slug)
    except AgentPostError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    from agentpost.config import resolve_under_dir

    if ch.adapter_mode == "playwright":
        profile_dir = resolve_under_dir(cfg.profiles_dir, ch.slug, label="channel slug")
        open_login_session(ch.platform, profile_dir)
        console.print(f"[green]Saved Playwright profile[/green] for {ch.slug}")
        return

    cred_path = resolve_under_dir(
        cfg.credentials_dir, ch.credentials_ref or f"{ch.slug}.json", label="credentials_ref"
    )

    if ch.platform == "youtube":
        if client_secrets is None:
            console.print("[red]Error:[/red] --client-secrets is required for YouTube API auth")
            raise typer.Exit(code=1)
        token_json = _run_google_oauth(client_secrets, YOUTUBE_UPLOAD_SCOPES, no_browser=no_browser)
        cred_path.write_text(token_json, encoding="utf-8")
        set_secure_file_permissions(cred_path)
        _warn_if_non_posix_permissions()
        console.print(f"[green]Saved YouTube OAuth token[/green] for {ch.slug}")
        return

    if ch.platform == "tiktok":
        token = ""
        if token_stdin:
            token = sys.stdin.readline().strip()
        elif os.environ.get("AGENTPOST_TIKTOK_ACCESS_TOKEN"):
            token = os.environ["AGENTPOST_TIKTOK_ACCESS_TOKEN"].strip()
        else:
            token = typer.prompt("TikTok access token", hide_input=True).strip()

        if not token:
            console.print("[red]Error:[/red] Empty TikTok access token")
            raise typer.Exit(code=1)

        cred_path.write_text(json.dumps({"access_token": token}), encoding="utf-8")
        set_secure_file_permissions(cred_path)
        _warn_if_non_posix_permissions()
        console.print(f"[green]Saved TikTok API credentials[/green] for {ch.slug}")
        return


@auth_app.command("drive")
def cmd_auth_drive(
    client_secrets: Path = typer.Option(
        ..., "--client-secrets", help="Path to Google OAuth client_secret.json"
    ),
    no_browser: bool = typer.Option(
        False, "--no-browser", help="Do not auto-open a browser during Google OAuth"
    ),
) -> None:
    """Authenticate source-level Google Drive access for downloading remote media assets."""
    cfg, _ = _bootstrap()
    token_json = _run_google_oauth(client_secrets, DRIVE_READONLY_SCOPES, no_browser=no_browser)
    token_path = cfg.credentials_dir / "gdrive_token.json"
    token_path.write_text(token_json, encoding="utf-8")
    set_secure_file_permissions(token_path)
    _warn_if_non_posix_permissions()
    console.print("[green]Saved Google Drive OAuth token.[/green]")


@app.command("import")
def cmd_import(
    file_path: Path = typer.Argument(..., exists=True, readable=True),
    fmt: Literal["auto", "json", "csv", "markdown"] = typer.Option("auto", "--format"),
    dry_run: bool = typer.Option(True, "--dry-run/--commit", help="Preview without DB writes"),
    year: int | None = typer.Option(None, "--year"),
    youtube_channel: str | None = typer.Option(None, "--youtube-channel"),
    tiktok_channel: str | None = typer.Option(None, "--tiktok-channel"),
    assets_dir: Path | None = typer.Option(None, "--assets-dir"),
    assets_map: Path | None = typer.Option(None, "--assets-map"),
) -> None:
    """Bulk-import a JSON, CSV, or Metricool-style Markdown schedule."""
    _, sf = _bootstrap()
    svc = PublicationService(sf)
    importer = ScheduleImporter(svc)
    opts = {}
    if year is not None:
        opts["year"] = year
    if youtube_channel is not None:
        opts["youtube_channel"] = youtube_channel
    if tiktok_channel is not None:
        opts["tiktok_channel"] = tiktok_channel
    if assets_dir is not None:
        opts["assets_dir"] = assets_dir
    if assets_map is not None:
        opts["assets_map"] = assets_map

    report = importer.import_file(file_path, fmt=fmt, dry_run=dry_run, **opts)
    mode_label = "DRY-RUN" if dry_run else "COMMITTED"
    console.print(
        f"[{mode_label}] created={report.created} updated={report.updated} "
        f"drafts={report.drafts} skipped={report.skipped} errors={len(report.errors)}"
    )
    for w in report.warnings:
        console.print(f"[yellow]warning:[/yellow] {w}")
    for e in report.errors:
        console.print(f"[red]error:[/red] {e}")
    if report.errors:
        raise typer.Exit(code=1)


@app.command("validate")
def cmd_validate(
    publication_id: str | None = typer.Argument(None),
    validate_all: bool = typer.Option(False, "--all", help="Validate all non-published items"),
) -> None:
    """Validate publication metadata and asset accessibility without uploading."""
    cfg, sf = _bootstrap()
    svc = PublicationService(sf)
    resolver = build_default_resolver(cfg)

    if publication_id:
        pubs = [svc.get_publication(publication_id)]
    elif validate_all:
        pubs = [
            p
            for p in svc.list_publications()
            if p.status not in {"published", "canceled"}
        ]
    else:
        console.print("[red]Error:[/red] Provide a publication_id or pass --all")
        raise typer.Exit(code=1)

    failed = 0
    for pub in pubs:
        errors = list(validate_publication_metadata(pub))
        errors.extend(resolver.validate_publication_assets(pub))
        if errors:
            failed += 1
            console.print(f"[red]INVALID[/red] {pub.id} ({pub.title}): {'; '.join(errors)}")
        else:
            console.print(f"[green]OK[/green] {pub.id} ({pub.title})")

    if failed:
        raise typer.Exit(code=1)


@app.command("run-once")
def cmd_run_once(
    dry_run: bool = typer.Option(False, "--dry-run", help="Simulate without uploading"),
    limit: int | None = typer.Option(None, "--limit", help="Maximum publications to process"),
) -> None:
    """Process dispatch-eligible publications once (ideal for cron / Task Scheduler)."""
    cfg, sf = _bootstrap()
    runner = WorkerRunner(
        sf,
        build_default_adapter_registry(cfg),
        build_default_resolver(cfg),
        QuotaTracker(sf),
        stale_upload_timeout_seconds=cfg.stale_upload_timeout_seconds,
    )
    summary = runner.run_once(dry_run=dry_run, limit=limit)
    console.print(
        f"processed={summary.processed} succeeded={summary.succeeded} "
        f"failed={summary.failed} skipped_quota={summary.skipped_quota} "
        f"promoted_published={summary.promoted_published} "
        f"recovered_stale={summary.recovered_stale_uploading}"
    )
    if summary.failed:
        raise typer.Exit(code=1)


@app.command("status")
def cmd_status() -> None:
    """Display upcoming queue, failures, and daily quota summary."""
    cfg, sf = _bootstrap()
    svc = PublicationService(sf)
    tz = ZoneInfo(cfg.timezone)
    pubs = svc.list_publications()

    table = Table(title=f"AgentPost Queue ({cfg.timezone})")
    table.add_column("ID", style="dim", max_width=8)
    table.add_column("Scheduled (Local)")
    table.add_column("Channel")
    table.add_column("Type")
    table.add_column("Status")
    table.add_column("Title")

    for p in pubs:
        local_ts = p.scheduled_at.astimezone(tz).strftime("%Y-%m-%d %H:%M")
        ch_slug = p.channel.slug if p.channel else p.channel_id[:8]
        table.add_row(p.id[:8], local_ts, ch_slug, p.content_type, p.status, p.title)

    console.print(table)


@app.command("mcp")
def cmd_mcp() -> None:
    """Run the AgentPost MCP server over stdio."""
    global console
    from agentpost.mcp_server import configure_stdio_logging

    console = Console(stderr=True)
    configure_stdio_logging()
    cfg = get_settings()
    run_stdio_mcp(cfg)


@app.command("serve")
def cmd_serve(
    host: str | None = typer.Option(None, "--host"),
    port: int | None = typer.Option(None, "--port"),
    desktop: bool = typer.Option(
        False,
        "--desktop",
        help="Run in desktop sidecar mode (auto-migrates DB and enables token-guarded shutdown)",
    ),
    allow_insecure_remote: bool = typer.Option(
        False,
        "--allow-insecure-remote",
        help="Allow binding outside localhost without AGENTPOST_API_TOKEN (NOT recommended)",
    ),
) -> None:
    """Start the FastAPI Web UI, /mcp HTTP endpoint, and background worker."""
    import uvicorn

    from agentpost.db.engine import run_migrations
    from agentpost.web.app import create_app
    from agentpost.web.auth import is_loopback_host, validate_bind_security

    cfg = get_settings()
    is_desktop = desktop or os.environ.get("AGENTPOST_DESKTOP_MODE", "").strip() in {"1", "true"}
    bind_host = host or ("127.0.0.1" if is_desktop else cfg.host)
    bind_port = port or cfg.port
    try:
        validate_bind_security(
            bind_host, cfg.api_token, allow_insecure_remote=allow_insecure_remote
        )
    except ValueError as exc:
        console.print(f"[red]Security error:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    cfg.ensure_dirs()
    if ":memory:" not in cfg.database_url:
        run_migrations(cfg.database_url)

    shutdown_token = os.environ.get("AGENTPOST_DESKTOP_SHUTDOWN_TOKEN", "").strip() or None
    server_holder: dict[str, uvicorn.Server] = {}

    def _trigger_shutdown() -> None:
        srv = server_holder.get("server")
        if srv is not None:
            srv.should_exit = True

    updates: dict[str, object] = {"host": bind_host, "port": bind_port}
    if is_desktop and is_loopback_host(bind_host):
        updates["api_token"] = None
    cfg = cfg.model_copy(update=updates)
    web_app = create_app(
        cfg,
        start_worker=True,
        desktop_mode=is_desktop,
        shutdown_token=shutdown_token,
        on_shutdown_request=_trigger_shutdown,
    )
    uv_config = uvicorn.Config(web_app, host=bind_host, port=bind_port)
    server = uvicorn.Server(uv_config)
    server_holder["server"] = server
    server.run()
