from __future__ import annotations

import asyncio
import contextlib
import hmac
import tempfile
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from agentpost.adapters.registry import build_default_adapter_registry
from agentpost.config import Settings
from agentpost.core.errors import AgentPostError, ConflictError, NotFoundError, ValidationError
from agentpost.core.importers import ScheduleImporter, normalize_slug
from agentpost.core.license import LicenseService
from agentpost.core.preferences import PreferencesService
from agentpost.core.publications import PublicationCreate, PublicationService, PublicationUpdate
from agentpost.core.quota import QuotaTracker, utc_day_key
from agentpost.core.validation import validate_publication_metadata
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.mcp_server import _serialize_channel, _serialize_publication, create_mcp_server
from agentpost.resources import get_templates_dir
from agentpost.sources.registry import build_default_resolver
from agentpost.web.auth import (
    SESSION_COOKIE_NAME,
    SHUTDOWN_TOKEN_HEADER,
    LocalhostSecurityMiddleware,
    TokenAuthMiddleware,
    is_loopback_host,
    make_session_cookie_value,
    verify_shutdown_token,
)
from agentpost.web.jobs import AuthJobRegistry
from agentpost.worker.runner import WorkerRunner


def create_app(
    settings: Settings,
    *,
    start_worker: bool = True,
    desktop_mode: bool = False,
    shutdown_token: str | None = None,
    on_shutdown_request: Callable[[], None] | None = None,
) -> FastAPI:
    """Create the FastAPI application with Web UI, REST API, and /mcp mount."""
    settings.ensure_dirs()
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    session_factory = make_session_factory(engine)

    pub_service = PublicationService(session_factory)
    quota_tracker = QuotaTracker(session_factory)
    license_service = LicenseService(settings, session_factory)
    prefs_service = PreferencesService(settings, session_factory)
    importer = ScheduleImporter(pub_service)
    resolver = build_default_resolver(settings)
    adapters = build_default_adapter_registry(settings)
    worker = WorkerRunner(
        session_factory,
        adapters,
        resolver,
        quota_tracker,
        stale_upload_timeout_seconds=settings.stale_upload_timeout_seconds,
    )
    auth_jobs = AuthJobRegistry()

    mcp_server = create_mcp_server(settings)
    mcp_http_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        host=settings.host,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        worker_task: asyncio.Task[None] | None = None

        async def _worker_loop() -> None:
            while not stop_event.is_set():
                try:
                    await asyncio.to_thread(worker.run_once)
                except Exception:
                    pass
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        stop_event.wait(),
                        timeout=max(5, settings.poll_interval_seconds),
                    )

        async with mcp_server.session_manager.run():
            if start_worker:
                worker_task = asyncio.create_task(_worker_loop())
            try:
                yield
            finally:
                stop_event.set()
                if worker_task is not None:
                    worker_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await worker_task

    app = FastAPI(title="AgentPost", version="0.1.0", lifespan=lifespan)
    app.state.auth_jobs = auth_jobs
    localhost_guard_enabled = (not settings.api_token) and (
        desktop_mode or is_loopback_host(settings.host)
    )
    app.add_middleware(LocalhostSecurityMiddleware, enabled=localhost_guard_enabled)
    app.add_middleware(TokenAuthMiddleware, api_token=settings.api_token)
    templates = Jinja2Templates(directory=str(get_templates_dir()))

    def _base_ctx(request: Request, active_nav: str) -> dict[str, Any]:
        eff_prefs = prefs_service.get_effective()
        return {
            "request": request,
            "active_nav": active_nav,
            "timezone": eff_prefs.timezone,
            "prefs": eff_prefs,
            "auth_enabled": bool(settings.api_token),
            "license_status": license_service.get_status(),
            "desktop_mode": desktop_mode,
        }

    # --- Health & Auth ---

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    if desktop_mode:

        @app.post("/api/desktop/shutdown")
        def desktop_shutdown(request: Request) -> JSONResponse:
            provided = request.headers.get(SHUTDOWN_TOKEN_HEADER)
            if not verify_shutdown_token(provided, shutdown_token):
                raise HTTPException(status_code=401, detail="Invalid desktop shutdown token")
            if on_shutdown_request is not None:
                on_shutdown_request()
            return JSONResponse({"status": "shutting_down"})

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "login.html",
            {**_base_ctx(request, "login"), "error": None},
        )

    @app.post("/login")
    def login_submit(request: Request, token: str = Form(...)):
        if not settings.api_token or not hmac.compare_digest(token.strip(), settings.api_token):
            return templates.TemplateResponse(
                request,
                "login.html",
                {**_base_ctx(request, "login"), "error": "Invalid API token."},
                status_code=401,
            )
        resp = RedirectResponse(url="/", status_code=303)
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=make_session_cookie_value(settings.api_token),
            httponly=True,
            secure=settings.cookie_secure or request.url.scheme == "https",
            samesite=settings.cookie_samesite,
        )
        return resp

    @app.post("/logout")
    def logout_submit():
        resp = RedirectResponse(url="/login", status_code=303)
        resp.delete_cookie(SESSION_COOKIE_NAME)
        return resp

    # --- Web UI (Jinja2 + HTMX) ---

    @app.get("/", response_class=HTMLResponse)
    def calendar_view(
        request: Request,
        status: str | None = None,
        channel: str | None = None,
        msg: str | None = None,
    ) -> HTMLResponse:
        ctx = _base_ctx(request, "calendar")
        tz = ZoneInfo(ctx["timezone"])
        all_pubs = pub_service.list_publications()
        pubs = pub_service.list_publications(
            status=status or None,
            channel_slug=channel or None,
        )
        rows = []
        for p in pubs:
            local_dt = p.scheduled_at.astimezone(tz)
            rows.append(
                {
                    "pub": p,
                    "local_date": local_dt.strftime("%Y-%m-%d"),
                    "local_time": local_dt.strftime("%H:%M"),
                    "channel_slug": p.channel.slug if p.channel else p.channel_id[:8],
                }
            )
        channels = pub_service.list_channels()
        worker_stats = {
            "queued": sum(1 for p in all_pubs if p.status == "scheduled"),
            "attention": sum(
                1 for p in all_pubs if p.status in {"failed", "needs_review", "paused_quota"}
            ),
            "published": sum(
                1 for p in all_pubs if p.status in {"scheduled_remote", "published"}
            ),
        }
        return templates.TemplateResponse(
            request,
            "calendar.html",
            {
                **ctx,
                "rows": rows,
                "channels": channels,
                "selected_status": status or "",
                "selected_channel": channel or "",
                "worker_stats": worker_stats,
                "message": msg,
            },
        )

    @app.post("/worker/run-now")
    def worker_run_now_form(dry_run: str = Form("0")):
        is_dry = dry_run.strip().lower() in {"1", "true", "yes"}
        summary = worker.run_once(dry_run=is_dry)
        label = "Dry-Run" if is_dry else "Worker"
        text = (
            f"{label}: processed={summary.processed}, succeeded={summary.succeeded}, "
            f"failed={summary.failed}, skipped_quota={summary.skipped_quota}, "
            f"promoted={summary.promoted_published}"
        )
        return RedirectResponse(url=f"/?msg={quote_plus(text)}", status_code=303)

    @app.post("/api/worker/run-now")
    def api_worker_run_now(dry_run: bool = False) -> dict[str, int]:
        summary = worker.run_once(dry_run=dry_run)
        return {
            "processed": summary.processed,
            "succeeded": summary.succeeded,
            "failed": summary.failed,
            "skipped_quota": summary.skipped_quota,
            "promoted_published": summary.promoted_published,
            "recovered_stale_uploading": summary.recovered_stale_uploading,
        }

    @app.get("/publications/new", response_class=HTMLResponse)
    def publication_new_form(request: Request) -> HTMLResponse:
        ctx = _base_ctx(request, "new")
        channels = pub_service.list_channels()
        return templates.TemplateResponse(
            request,
            "publication_new.html",
            {**ctx, "channels": channels, "error": None, "form": {}},
        )

    @app.post("/publications/new")
    def publication_new_submit(
        request: Request,
        channel_slug: str = Form(...),
        content_type: str = Form(...),
        title: str = Form(...),
        description: str = Form(""),
        scheduled_local: str = Form(...),
        tags: str = Form(""),
        hashtags: str = Form(""),
        video_source: str = Form(""),
        thumbnail_source: str = Form(""),
        subtitle_source: str = Form(""),
        privacy: str = Form("public"),
        language: str = Form("es"),
        status: str = Form("scheduled"),
        synthetic_content: str = Form(""),
        made_for_kids: str = Form(""),
        idempotency_key: str = Form(""),
    ):
        ctx = _base_ctx(request, "new")
        tz_name = ctx["timezone"]
        form_vals = {
            "channel_slug": channel_slug,
            "content_type": content_type,
            "title": title,
            "description": description,
            "scheduled_local": scheduled_local,
            "tags": tags,
            "hashtags": hashtags,
            "video_source": video_source,
            "thumbnail_source": thumbnail_source,
            "subtitle_source": subtitle_source,
            "privacy": privacy,
            "language": language,
            "status": status,
        }
        try:
            tz = ZoneInfo(tz_name)
            sched_utc = datetime.fromisoformat(scheduled_local).replace(tzinfo=tz).astimezone(UTC)
            tag_list = [t.strip() for t in tags.replace(";", ",").split(",") if t.strip()]
            hash_list = [h.strip() for h in hashtags.replace(",", " ").split() if h.strip()]
            sub_uri = subtitle_source.strip()
            subtitles = (
                [{"source": sub_uri, "language": language or "es", "name": "Subtitles"}]
                if sub_uri
                else []
            )
            key = idempotency_key.strip() or (
                f"{sched_utc.date().isoformat()}:{channel_slug}:{content_type}:"
                f"{normalize_slug(title)[:40]}"
            )
            pub = pub_service.schedule_publication(
                PublicationCreate(
                    idempotency_key=key,
                    channel_slug=channel_slug,
                    content_type=content_type,  # type: ignore[arg-type]
                    scheduled_at=sched_utc,
                    timezone=tz_name,
                    title=title,
                    description=description,
                    tags=tag_list,
                    hashtags=hash_list,
                    video_source=video_source.strip(),
                    thumbnail_source=thumbnail_source.strip() or None,
                    subtitles=subtitles,
                    privacy=privacy,  # type: ignore[arg-type]
                    language=language or "es",
                    synthetic_content=synthetic_content.lower() in {"1", "true", "on", "yes"},
                    made_for_kids=made_for_kids.lower() in {"1", "true", "on", "yes"},
                    status=status,  # type: ignore[arg-type]
                )
            )
            return RedirectResponse(url=f"/publications/{pub.id}?msg=Created", status_code=303)
        except (AgentPostError, ValueError) as exc:
            return templates.TemplateResponse(
                request,
                "publication_new.html",
                {
                    **ctx,
                    "channels": pub_service.list_channels(),
                    "error": str(exc),
                    "form": form_vals,
                },
                status_code=400,
            )

    @app.get("/import", response_class=HTMLResponse)
    def import_page(request: Request) -> HTMLResponse:
        ctx = _base_ctx(request, "import")
        return templates.TemplateResponse(
            request,
            "import.html",
            {
                **ctx,
                "channels": pub_service.list_channels(),
                "report": None,
                "mode_label": None,
                "error": None,
            },
        )

    @app.post("/import", response_class=HTMLResponse)
    async def import_submit(
        request: Request,
        schedule_file: UploadFile = File(...),
        fmt: str = Form("auto"),
        mode: str = Form("dry_run"),
        year: str = Form(""),
        youtube_channel: str = Form(""),
        tiktok_channel: str = Form(""),
        assets_dir: str = Form(""),
    ) -> HTMLResponse:
        ctx = _base_ctx(request, "import")
        is_dry = mode != "commit"
        raw_bytes = await schedule_file.read()
        if len(raw_bytes) > 5 * 1024 * 1024:
            return templates.TemplateResponse(
                request,
                "import.html",
                {
                    **ctx,
                    "channels": pub_service.list_channels(),
                    "report": None,
                    "mode_label": None,
                    "error": "Schedule file exceeds 5 MB limit.",
                },
                status_code=400,
            )

        suffix = Path(schedule_file.filename or "schedule.json").suffix.lower() or ".json"
        opts: dict[str, Any] = {"timezone": ctx["timezone"]}
        if year.strip():
            opts["year"] = int(year.strip())
        if youtube_channel.strip():
            opts["youtube_channel"] = youtube_channel.strip()
        if tiktok_channel.strip():
            opts["tiktok_channel"] = tiktok_channel.strip()
        if assets_dir.strip():
            opts["assets_dir"] = assets_dir.strip()

        report = None
        error_msg = None
        with tempfile.TemporaryDirectory(prefix="agentpost_import_") as tmp_dir:
            tmp_path = Path(tmp_dir) / f"upload{suffix}"
            tmp_path.write_bytes(raw_bytes)
            try:
                report = importer.import_file(
                    tmp_path,
                    fmt=fmt,  # type: ignore[arg-type]
                    dry_run=is_dry,
                    **opts,
                )
            except (AgentPostError, ValueError) as exc:
                error_msg = str(exc)

        return templates.TemplateResponse(
            request,
            "import.html",
            {
                **ctx,
                "channels": pub_service.list_channels(),
                "report": report,
                "mode_label": "Dry-Run Preview" if is_dry else "Committed",
                "error": error_msg,
            },
            status_code=400 if error_msg else 200,
        )

    @app.get("/publications/{pub_id}", response_class=HTMLResponse)
    def publication_detail(request: Request, pub_id: str, msg: str | None = None) -> HTMLResponse:
        try:
            pub = pub_service.get_publication(pub_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        tz = ZoneInfo(pub.timezone)
        local_iso = pub.scheduled_at.astimezone(tz).strftime("%Y-%m-%dT%H:%M")
        return templates.TemplateResponse(
            request,
            "publication_detail.html",
            {
                **_base_ctx(request, "calendar"),
                "pub": pub,
                "local_iso": local_iso,
                "message": msg,
                "validation_errors": None,
            },
        )

    @app.post("/publications/{pub_id}/update")
    def publication_update_form(
        pub_id: str,
        title: str = Form(...),
        description: str = Form(""),
        scheduled_local: str = Form(...),
    ):
        try:
            pub = pub_service.get_publication(pub_id)
            tz = ZoneInfo(pub.timezone)
            dt = datetime.fromisoformat(scheduled_local).replace(tzinfo=tz).astimezone(UTC)
            pub_service.update_publication(
                pub_id,
                PublicationUpdate(title=title, description=description, scheduled_at=dt),
            )
            return RedirectResponse(url=f"/publications/{pub_id}?msg=Saved", status_code=303)
        except AgentPostError as exc:
            return RedirectResponse(url=f"/publications/{pub_id}?msg={exc}", status_code=303)

    @app.post("/publications/{pub_id}/validate", response_class=HTMLResponse)
    def publication_validate_action(request: Request, pub_id: str) -> HTMLResponse:
        try:
            pub = pub_service.get_publication(pub_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        errors = list(validate_publication_metadata(pub))
        errors.extend(resolver.validate_publication_assets(pub))
        tz = ZoneInfo(pub.timezone)
        local_iso = pub.scheduled_at.astimezone(tz).strftime("%Y-%m-%dT%H:%M")
        msg = "Validation passed." if not errors else "Validation found issues."
        return templates.TemplateResponse(
            request,
            "publication_detail.html",
            {
                **_base_ctx(request, "calendar"),
                "pub": pub,
                "local_iso": local_iso,
                "message": msg,
                "validation_errors": errors,
            },
        )

    @app.post("/publications/{pub_id}/retry")
    def publication_retry_action(pub_id: str):
        try:
            pub_service.retry_publication(pub_id)
            return RedirectResponse(
                url=f"/publications/{pub_id}?msg=Re-queued+for+retry", status_code=303
            )
        except AgentPostError as exc:
            return RedirectResponse(url=f"/publications/{pub_id}?msg={exc}", status_code=303)

    @app.post("/publications/{pub_id}/cancel")
    def publication_cancel_action(pub_id: str):
        try:
            pub_service.cancel_publication(pub_id)
            return RedirectResponse(url=f"/publications/{pub_id}?msg=Canceled", status_code=303)
        except AgentPostError as exc:
            return RedirectResponse(url=f"/publications/{pub_id}?msg={exc}", status_code=303)

    @app.get("/channels", response_class=HTMLResponse)
    def channels_view(request: Request, msg: str | None = None) -> HTMLResponse:
        day = utc_day_key()
        channels = pub_service.list_channels()
        items = [_serialize_channel(ch, quota_tracker, day) for ch in channels]
        return templates.TemplateResponse(
            request,
            "channels.html",
            {
                **_base_ctx(request, "channels"),
                "channels": items,
                "day_utc": day,
                "message": msg,
                "host": settings.host,
                "port": settings.port,
            },
        )

    @app.post("/settings/license")
    def save_license_key(license_key: str = Form("")):
        license_service.save_key(license_key)
        return RedirectResponse(url="/channels?msg=License+updated", status_code=303)

    # --- JSON REST API ---

    @app.get("/api/channels")
    def api_list_channels() -> dict[str, Any]:
        day = utc_day_key()
        channels = pub_service.list_channels()
        return {"channels": [_serialize_channel(ch, quota_tracker, day) for ch in channels]}

    @app.get("/api/publications")
    def api_list_publications(
        status: str | None = None,
        channel_slug: str | None = None,
    ) -> dict[str, Any]:
        pubs = pub_service.list_publications(status=status, channel_slug=channel_slug)
        return {"publications": [_serialize_publication(p) for p in pubs]}

    @app.get("/api/publications/{pub_id}")
    def api_get_publication(pub_id: str) -> dict[str, Any]:
        try:
            pub = pub_service.get_publication(pub_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _serialize_publication(pub, include_runs=True)

    @app.post("/api/publications/{pub_id}/cancel")
    def api_cancel_publication(pub_id: str) -> JSONResponse:
        try:
            pub_service.cancel_publication(pub_id)
            loaded = pub_service.get_publication(pub_id)
            return JSONResponse(_serialize_publication(loaded))
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ConflictError, ValidationError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/publications/{pub_id}/retry")
    def api_retry_publication(pub_id: str) -> JSONResponse:
        try:
            pub_service.retry_publication(pub_id)
            loaded = pub_service.get_publication(pub_id)
            return JSONResponse(_serialize_publication(loaded))
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ConflictError, ValidationError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # Register MCP Streamable HTTP route directly at /mcp (avoids Mount 307 redirect)
    app.router.routes.extend(mcp_http_app.routes)

    return app
