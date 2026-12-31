from __future__ import annotations

import asyncio
import contextlib
import hmac
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from agentpost.adapters.registry import build_default_adapter_registry
from agentpost.config import Settings
from agentpost.core.errors import AgentPostError, ConflictError, NotFoundError, ValidationError
from agentpost.core.license import LicenseService
from agentpost.core.publications import PublicationService, PublicationUpdate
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
        return {
            "request": request,
            "active_nav": active_nav,
            "timezone": settings.timezone,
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
    ) -> HTMLResponse:
        tz = ZoneInfo(settings.timezone)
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
        return templates.TemplateResponse(
            request,
            "calendar.html",
            {
                **_base_ctx(request, "calendar"),
                "rows": rows,
                "channels": channels,
                "selected_status": status or "",
                "selected_channel": channel or "",
            },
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
