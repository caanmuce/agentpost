from __future__ import annotations

import asyncio
import calendar as pycal
import contextlib
import hmac
import secrets
import tempfile
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from agentpost import __version__
from agentpost.adapters.registry import build_default_adapter_registry
from agentpost.config import Settings, resolve_under_dir
from agentpost.core.errors import AgentPostError, ConflictError, NotFoundError, ValidationError
from agentpost.core.importers import ScheduleImporter, normalize_slug
from agentpost.core.license import LicenseService
from agentpost.core.preferences import PreferencesService
from agentpost.core.publications import PublicationCreate, PublicationService, PublicationUpdate
from agentpost.core.quota import QuotaTracker, utc_day_key
from agentpost.core.validation import validate_publication_metadata
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.mcp_server import _serialize_channel, _serialize_publication, create_mcp_server
from agentpost.resources import get_static_dir, get_templates_dir
from agentpost.sources.local import validate_local_file_path
from agentpost.sources.registry import build_default_resolver
from agentpost.web.auth import (
    CSRF_FORM_FIELD,
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SHUTDOWN_TOKEN_HEADER,
    LocalhostSecurityMiddleware,
    TokenAuthMiddleware,
    is_loopback_host,
    make_csrf_token,
    make_session_cookie_value,
    validate_csrf_headers,
    verify_bearer_token,
    verify_csrf_token,
    verify_session_cookie_value,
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

    csrf_secret = settings.api_token or secrets.token_hex(32)
    csrf_token = make_csrf_token(csrf_secret)

    async def _csrf_guard(request: Request) -> None:
        if request.method.upper() not in {"POST", "PUT", "PATCH", "DELETE"}:
            return
        path = request.url.path
        if path in {"/login", "/api/desktop/shutdown"}:
            return
        if settings.api_token and verify_bearer_token(
            request.headers.get("authorization"), settings.api_token
        ):
            return

        err = validate_csrf_headers(request)
        if err is not None:
            raise HTTPException(status_code=403, detail=err)

        cookie_authed = bool(
            settings.api_token
            and verify_session_cookie_value(
                request.cookies.get(SESSION_COOKIE_NAME), settings.api_token
            )
        )
        provided_csrf = request.headers.get(CSRF_HEADER_NAME)
        if provided_csrf is None:
            content_type = (request.headers.get("content-type") or "").lower()
            if content_type.startswith(
                ("application/x-www-form-urlencoded", "multipart/form-data")
            ):
                form = await request.form()
                raw_val = form.get(CSRF_FORM_FIELD)
                if isinstance(raw_val, str):
                    provided_csrf = raw_val
        if cookie_authed:
            if not verify_csrf_token(provided_csrf, csrf_secret):
                raise HTTPException(status_code=403, detail="Missing or invalid CSRF token")
        elif provided_csrf is not None and not verify_csrf_token(provided_csrf, csrf_secret):
            raise HTTPException(status_code=403, detail="Invalid CSRF token")

    app = FastAPI(
        title="AgentPost",
        version=__version__,
        lifespan=lifespan,
        dependencies=[Depends(_csrf_guard)],
    )
    app.state.auth_jobs = auth_jobs
    localhost_guard_enabled = (not settings.api_token) and (
        desktop_mode or is_loopback_host(settings.host)
    )
    app.add_middleware(LocalhostSecurityMiddleware, enabled=localhost_guard_enabled)
    app.add_middleware(
        TokenAuthMiddleware,
        api_token=settings.api_token,
        desktop_mode=desktop_mode,
    )
    templates = Jinja2Templates(directory=str(get_templates_dir()))
    _status_labels = {
        "draft": "Draft",
        "scheduled": "Scheduled",
        "uploading": "Uploading",
        "scheduled_remote": "Scheduled (remote)",
        "published": "Published",
        "paused_quota": "Paused (quota)",
        "needs_review": "Needs review",
        "failed": "Failed",
        "canceled": "Canceled",
    }
    _content_type_labels = {
        "youtube_long": "Long",
        "long": "Long",
        "youtube_short": "Short",
        "short": "Short",
        "tiktok": "TikTok",
    }
    templates.env.filters["status_label"] = lambda s: _status_labels.get(
        str(s), str(s).replace("_", " ").capitalize()
    )
    templates.env.filters["content_type_label"] = lambda t: _content_type_labels.get(
        str(t), str(t)
    )
    static_dir = get_static_dir()
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    def _base_ctx(request: Request, active_nav: str) -> dict[str, Any]:
        eff_prefs = prefs_service.get_effective()
        all_pubs = pub_service.list_publications()
        all_channels = pub_service.list_channels()
        nav_counts = {
            "queued": sum(1 for p in all_pubs if p.status == "scheduled"),
            "attention": sum(
                1 for p in all_pubs if p.status in {"failed", "needs_review", "paused_quota"}
            ),
            "channels": len(all_channels),
        }
        return {
            "request": request,
            "active_nav": active_nav,
            "app_version": __version__,
            "worker_running": start_worker,
            "nav_counts": nav_counts,
            "timezone": eff_prefs.timezone,
            "prefs": eff_prefs,
            "auth_enabled": bool(settings.api_token),
            "license_status": license_service.get_status(),
            "desktop_mode": desktop_mode,
            "csrf_token": csrf_token,
        }

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        accept = (request.headers.get("accept") or "").lower()
        path = request.url.path
        if (
            "text/html" in accept
            and not path.startswith("/api/")
            and not path.startswith("/mcp")
            and exc.status_code in {404, 500}
        ):
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    **_base_ctx(request, ""),
                    "status_code": exc.status_code,
                    "detail": exc.detail,
                },
                status_code=exc.status_code,
            )
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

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

    def _build_calendar_grid(
        rows: list[dict[str, Any]],
        *,
        month_param: str | None,
        today_local: date,
    ) -> dict[str, Any]:
        year, month = today_local.year, today_local.month
        if month_param:
            parts = month_param.strip().split("-")
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                y_val, m_val = int(parts[0]), int(parts[1])
                if 1970 <= y_val <= 2100 and 1 <= m_val <= 12:
                    year, month = y_val, m_val

        by_day: dict[str, list[dict[str, Any]]] = {}
        for item in rows:
            by_day.setdefault(item["local_date"], []).append(item)

        cal = pycal.Calendar(firstweekday=0)  # Monday..Sunday
        today_str = today_local.isoformat()
        cells = []
        for day_dt in cal.itermonthdates(year, month):
            d_str = day_dt.isoformat()
            cells.append(
                {
                    "date_str": d_str,
                    "day_num": day_dt.day,
                    "in_month": day_dt.month == month,
                    "is_today": d_str == today_str,
                    "events": by_day.get(d_str, []),
                }
            )

        prev_y, prev_m = (year - 1, 12) if month == 1 else (year, month - 1)
        next_y, next_m = (year + 1, 1) if month == 12 else (year, month + 1)
        return {
            "month_str": f"{year:04d}-{month:02d}",
            "month_label": f"{pycal.month_name[month]} {year}",
            "prev_month": f"{prev_y:04d}-{prev_m:02d}",
            "next_month": f"{next_y:04d}-{next_m:02d}",
            "today_month": f"{today_local.year:04d}-{today_local.month:02d}",
            "cells": cells,
        }

    def _build_calendar_week(
        rows: list[dict[str, Any]],
        *,
        week_param: str | None,
        month_param: str | None,
        today_local: date,
    ) -> dict[str, Any]:
        anchor = today_local
        if week_param:
            with contextlib.suppress(ValueError):
                anchor = date.fromisoformat(week_param.strip())
        elif month_param:
            parts = month_param.strip().split("-")
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                y_val, m_val = int(parts[0]), int(parts[1])
                if 1970 <= y_val <= 2100 and 1 <= m_val <= 12:
                    if (y_val, m_val) != (today_local.year, today_local.month):
                        anchor = date(y_val, m_val, 1)

        monday = anchor - timedelta(days=anchor.weekday())
        sunday = monday + timedelta(days=6)
        by_day: dict[str, list[dict[str, Any]]] = {}
        for item in rows:
            by_day.setdefault(item["local_date"], []).append(item)

        today_str = today_local.isoformat()
        days = []
        for offset in range(7):
            d = monday + timedelta(days=offset)
            d_str = d.isoformat()
            days.append(
                {
                    "date_str": d_str,
                    "weekday_short": pycal.day_abbr[d.weekday()],
                    "month_short": pycal.month_abbr[d.month],
                    "day_num": d.day,
                    "is_today": d_str == today_str,
                    "events": by_day.get(d_str, []),
                }
            )

        if monday.year == sunday.year:
            week_label = (
                f"{pycal.month_abbr[monday.month]} {monday.day} – "
                f"{pycal.month_abbr[sunday.month]} {sunday.day}, {sunday.year}"
            )
        else:
            week_label = (
                f"{pycal.month_abbr[monday.month]} {monday.day}, {monday.year} – "
                f"{pycal.month_abbr[sunday.month]} {sunday.day}, {sunday.year}"
            )
        today_monday = today_local - timedelta(days=today_local.weekday())
        return {
            "week_str": monday.isoformat(),
            "week_label": week_label,
            "prev_week": (monday - timedelta(days=7)).isoformat(),
            "next_week": (monday + timedelta(days=7)).isoformat(),
            "today_week": today_monday.isoformat(),
            "days": days,
        }

    @app.get("/", response_class=HTMLResponse)
    def calendar_view(
        request: Request,
        status: str | None = None,
        channel: str | None = None,
        platform: str | None = None,
        month: str | None = None,
        week: str | None = None,
        msg: str | None = None,
    ) -> HTMLResponse:
        ctx = _base_ctx(request, "calendar")
        tz = ZoneInfo(ctx["timezone"])
        all_pubs = pub_service.list_publications()
        pubs = pub_service.list_publications(
            status=status or None,
            channel_slug=channel or None,
        )
        selected_platform = (platform or "").strip().lower()
        if selected_platform in {"youtube", "tiktok"}:
            pubs = [p for p in pubs if p.channel and p.channel.platform == selected_platform]
        else:
            selected_platform = ""

        rows = []
        for p in pubs:
            local_dt = p.scheduled_at.astimezone(tz)
            ch = p.channel
            rows.append(
                {
                    "pub": p,
                    "local_date": local_dt.strftime("%Y-%m-%d"),
                    "local_time": local_dt.strftime("%H:%M"),
                    "channel_slug": ch.slug if ch else p.channel_id[:8],
                    "channel_name": ch.display_name if ch else p.channel_id[:8],
                    "platform": ch.platform if ch else "youtube",
                    "adapter_mode": ch.adapter_mode if ch else "",
                }
            )
        channels = pub_service.list_channels()
        today_local = datetime.now(tz).date()
        calendar_grid = _build_calendar_grid(rows, month_param=month, today_local=today_local)
        calendar_week = _build_calendar_week(
            rows, week_param=week, month_param=month, today_local=today_local
        )
        worker_stats = {
            "total": len(all_pubs),
            "queued": sum(1 for p in all_pubs if p.status == "scheduled"),
            "needs_review": sum(1 for p in all_pubs if p.status == "needs_review"),
            "failed": sum(1 for p in all_pubs if p.status == "failed"),
            "attention": sum(
                1 for p in all_pubs if p.status in {"failed", "needs_review", "paused_quota"}
            ),
            "published": sum(
                1 for p in all_pubs if p.status in {"scheduled_remote", "published"}
            ),
            "active_channels": len(channels),
        }
        return templates.TemplateResponse(
            request,
            "calendar.html",
            {
                **ctx,
                "rows": rows,
                "channels": channels,
                "calendar_grid": calendar_grid,
                "calendar_week": calendar_week,
                "selected_status": status or "",
                "selected_channel": channel or "",
                "selected_platform": selected_platform,
                "selected_month": calendar_grid["month_str"],
                "selected_week": calendar_week["week_str"],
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
    def publication_new_form(
        request: Request,
        date_param: str | None = None,
    ) -> HTMLResponse:
        ctx = _base_ctx(request, "new")
        channels = pub_service.list_channels()
        form_defaults: dict[str, str] = {}
        raw_date = (request.query_params.get("date") or date_param or "").strip()
        if raw_date:
            with contextlib.suppress(ValueError):
                parsed_day = date.fromisoformat(raw_date)
                form_defaults["scheduled_local"] = f"{parsed_day.isoformat()}T09:00"
        return templates.TemplateResponse(
            request,
            "publication_new.html",
            {**ctx, "channels": channels, "error": None, "form": form_defaults},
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

    _THUMB_MEDIA_TYPES = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }

    def _resolve_local_thumbnail(raw_source: str | None) -> tuple[Path, str] | None:
        raw = (raw_source or "").strip()
        if not raw or raw.startswith(("http://", "https://", "gdrive://")):
            return None
        try:
            validated = validate_local_file_path(raw, settings)
            resolved = validated.resolve(strict=True)
            if not resolved.is_file() or resolved.stat().st_size > 5 * 1024 * 1024:
                return None
        except (ValidationError, OSError):
            return None
        media_type = _THUMB_MEDIA_TYPES.get(resolved.suffix.lower())
        if media_type is None:
            return None
        return resolved, media_type

    @app.get("/publications/{pub_id}/thumbnail")
    def publication_thumbnail(pub_id: str):
        try:
            pub = pub_service.get_publication(pub_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        resolved = _resolve_local_thumbnail(pub.thumbnail_source)
        if resolved is None:
            raise HTTPException(status_code=404, detail="Local thumbnail not available")
        thumb_path, media_type = resolved
        return FileResponse(
            thumb_path,
            media_type=media_type,
            headers={"Cache-Control": "private, max-age=60"},
        )

    def _detail_ctx(request: Request, pub: Any, *, msg: str | None, errors: Any) -> dict[str, Any]:
        tz = ZoneInfo(pub.timezone)
        local_dt = pub.scheduled_at.astimezone(tz)
        ch = pub.channel
        return {
            **_base_ctx(request, "calendar"),
            "pub": pub,
            "local_iso": local_dt.strftime("%Y-%m-%dT%H:%M"),
            "local_display": local_dt.strftime("%b %d, %Y · %H:%M"),
            "channel_display_name": ch.display_name if ch else pub.channel_id[:8],
            "channel_slug": ch.slug if ch else pub.channel_id[:8],
            "channel_platform": ch.platform if ch else (
                "tiktok" if pub.content_type == "tiktok" else "youtube"
            ),
            "has_local_thumbnail": _resolve_local_thumbnail(pub.thumbnail_source) is not None,
            "message": msg,
            "validation_errors": errors,
        }

    @app.get("/publications/{pub_id}", response_class=HTMLResponse)
    def publication_detail(request: Request, pub_id: str, msg: str | None = None) -> HTMLResponse:
        try:
            pub = pub_service.get_publication(pub_id)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return templates.TemplateResponse(
            request,
            "publication_detail.html",
            _detail_ctx(request, pub, msg=msg, errors=None),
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
        msg = "Validation passed." if not errors else "Validation found issues."
        return templates.TemplateResponse(
            request,
            "publication_detail.html",
            _detail_ctx(request, pub, msg=msg, errors=errors),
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

    def _is_channel_connected(ch: Any) -> bool:
        try:
            if ch.adapter_mode == "playwright":
                prof = resolve_under_dir(settings.profiles_dir, ch.slug, label="channel slug")
                return prof.is_dir() and any(prof.iterdir())
            cred_ref = (ch.credentials_ref or "").strip()
            if not cred_ref:
                return False
            cred_path = resolve_under_dir(
                settings.credentials_dir, cred_ref, label="credentials_ref"
            )
            return cred_path.is_file()
        except ValidationError:
            return False

    def _is_drive_connected() -> bool:
        return (
            (settings.credentials_dir / "gdrive_token.json").is_file()
            or (settings.credentials_dir / "gdrive_service_account.json").is_file()
            or bool(
                settings.gdrive_credentials_file and settings.gdrive_credentials_file.is_file()
            )
        )

    def _build_mcp_context(request: Request) -> dict[str, Any]:
        import os
        import shlex

        active_port = request.url.port or settings.port
        sidecar_path = os.environ.get("AGENTPOST_SIDECAR_PATH", "").strip()
        is_ephemeral = (
            sidecar_path.startswith(("/tmp/.mount_", "/Volumes/"))
            or "/AppTranslocation/" in sidecar_path
            or "/.mount_" in sidecar_path
        )
        mcp_http_url = f"http://127.0.0.1:{active_port}/mcp"
        mcp_command = (
            sidecar_path
            if (desktop_mode and sidecar_path and not is_ephemeral)
            else "agentpost"
        )
        is_windows_path = "\\" in mcp_command or (
            len(mcp_command) >= 2 and mcp_command[1] == ":" and mcp_command[0].isalpha()
        )
        if is_windows_path:
            escaped_win = mcp_command.replace('"', '\\"')
            mcp_command_cli = f'"{escaped_win}"'
        else:
            mcp_command_cli = shlex.quote(mcp_command)
        return {
            "active_port": active_port,
            "non_default_port": active_port != 8765,
            "mcp_http_url": mcp_http_url,
            "mcp_command": mcp_command,
            "mcp_command_cli": mcp_command_cli,
            "is_ephemeral_mount": is_ephemeral,
        }

    @app.get("/channels", response_class=HTMLResponse)
    def channels_view(
        request: Request,
        msg: str | None = None,
        job_id: str | None = None,
    ) -> HTMLResponse:
        from agentpost.adapters.youtube_pw import (
            detect_playwright_browser_channel,
            is_playwright_sdk_installed,
        )
        from agentpost.web.auth import is_local_gui_allowed

        ctx = _base_ctx(request, "channels")
        day = utc_day_key()
        channels = pub_service.list_channels()
        items = []
        for ch in channels:
            serialized = _serialize_channel(ch, quota_tracker, day)
            serialized["connected"] = _is_channel_connected(ch)
            serialized["publish_mode"] = (ch.config or {}).get("publish_mode", "inbox")
            limit = serialized.get("daily_quota_limit")
            used = serialized.get("quota_used_today", 0) or 0
            if limit and limit > 0:
                pct = min(100, round((used / limit) * 100))
                serialized["quota_pct"] = pct
                serialized["quota_remaining"] = max(0, limit - used)
                serialized["quota_level"] = (
                    "danger" if pct >= 90 else ("warn" if pct >= 75 else "ok")
                )
            else:
                serialized["quota_pct"] = None
                serialized["quota_remaining"] = None
                serialized["quota_level"] = "ok"
            items.append(serialized)

        local_gui = is_local_gui_allowed(settings, desktop_mode=desktop_mode)
        active_job = auth_jobs.get(job_id) if job_id else None
        return templates.TemplateResponse(
            request,
            "channels.html",
            {
                **ctx,
                "channels": items,
                "day_utc": day,
                "message": msg,
                "host": settings.host,
                "port": settings.port,
                "local_gui_allowed": local_gui,
                "drive_connected": _is_drive_connected(),
                "browser_readiness": detect_playwright_browser_channel(),
                "playwright_sdk_installed": is_playwright_sdk_installed(),
                "active_job": active_job,
                "mcp_ctx": _build_mcp_context(request),
            },
        )

    @app.post("/channels/add")
    def channels_add_submit(
        slug: str = Form(""),
        platform: str = Form(...),
        adapter_mode: str = Form("playwright"),
        display_name: str = Form(...),
        publish_mode: str = Form("inbox"),
        daily_quota_limit: str = Form(""),
    ):
        clean_slug = normalize_slug(slug.strip() or display_name.strip())
        cred_ref = f"{clean_slug}.json" if adapter_mode == "api" else clean_slug
        quota_val = int(daily_quota_limit.strip()) if daily_quota_limit.strip() else None
        cfg = (
            {"publish_mode": publish_mode}
            if platform == "tiktok" and adapter_mode == "api"
            else {}
        )
        try:
            pub_service.create_channel(
                slug=clean_slug,
                platform=platform,  # type: ignore[arg-type]
                adapter_mode=adapter_mode,  # type: ignore[arg-type]
                display_name=display_name.strip(),
                credentials_ref=cred_ref,
                daily_quota_limit=quota_val,
                config=cfg,
            )
            return RedirectResponse(
                url=f"/channels?msg={quote_plus(f'Channel {clean_slug} added.')}",
                status_code=303,
            )
        except (AgentPostError, ValueError) as exc:
            return RedirectResponse(
                url=f"/channels?msg={quote_plus(str(exc))}",
                status_code=303,
            )

    @app.post("/channels/{slug}/delete")
    def channels_delete_submit(slug: str):
        try:
            pub_service.delete_channel(
                slug,
                credentials_dir=settings.credentials_dir,
                profiles_dir=settings.profiles_dir,
            )
            return RedirectResponse(
                url=f"/channels?msg={quote_plus(f'Channel {slug} deleted.')}",
                status_code=303,
            )
        except AgentPostError as exc:
            return RedirectResponse(
                url=f"/channels?msg={quote_plus(str(exc))}",
                status_code=303,
            )

    @app.post("/channels/{slug}/auth/playwright")
    def channel_auth_playwright(slug: str):
        from agentpost.adapters.youtube_pw import open_gui_login_session
        from agentpost.web.auth import is_local_gui_allowed

        if not is_local_gui_allowed(settings, desktop_mode=desktop_mode):
            raise HTTPException(
                status_code=400,
                detail="Interactive browser login is only available in local/desktop mode.",
            )
        try:
            ch = pub_service.get_channel_by_slug(slug)
            profile_dir = resolve_under_dir(settings.profiles_dir, ch.slug, label="channel slug")
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        job = auth_jobs.start(
            f"playwright_login:{ch.slug}",
            lambda cancel_ev: open_gui_login_session(
                ch.platform, profile_dir, cancel_event=cancel_ev
            ),
        )
        return RedirectResponse(url=f"/channels?job_id={job.id}", status_code=303)

    @app.post("/channels/{slug}/auth/youtube")
    async def channel_auth_youtube_oauth(
        slug: str,
        client_secrets_file: UploadFile = File(...),
    ):
        from agentpost.adapters.youtube_api import YOUTUBE_UPLOAD_SCOPES
        from agentpost.web.auth import is_local_gui_allowed
        from agentpost.web.oauth_local import (
            parse_uploaded_json,
            run_cancelable_local_google_oauth,
            validate_client_secrets_json,
        )

        if not is_local_gui_allowed(settings, desktop_mode=desktop_mode):
            raise HTTPException(
                status_code=400,
                detail="Local Google OAuth is only available in local/desktop mode; "
                "upload a pre-authorized token.json instead.",
            )
        try:
            ch = pub_service.get_channel_by_slug(slug)
            dest = resolve_under_dir(
                settings.credentials_dir,
                ch.credentials_ref or f"{ch.slug}.json",
                label="credentials_ref",
            )
            raw = await client_secrets_file.read()
            cfg = parse_uploaded_json(raw, label="client_secret.json")
            validate_client_secrets_json(cfg)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        job = auth_jobs.start(
            f"youtube_oauth:{ch.slug}",
            lambda cancel_ev: run_cancelable_local_google_oauth(
                cfg, YOUTUBE_UPLOAD_SCOPES, dest, cancel_event=cancel_ev
            ),
        )
        return RedirectResponse(url=f"/channels?job_id={job.id}", status_code=303)

    @app.post("/channels/{slug}/auth/youtube-token")
    async def channel_auth_youtube_token(
        slug: str,
        token_file: UploadFile = File(...),
    ):
        import json

        from agentpost.config import set_secure_file_permissions
        from agentpost.web.oauth_local import parse_uploaded_json, validate_oauth_token_json

        try:
            ch = pub_service.get_channel_by_slug(slug)
            dest = resolve_under_dir(
                settings.credentials_dir,
                ch.credentials_ref or f"{ch.slug}.json",
                label="credentials_ref",
            )
            raw = await token_file.read()
            parsed = parse_uploaded_json(raw, label="token.json")
            validate_oauth_token_json(parsed)
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        dest.write_text(json.dumps(parsed), encoding="utf-8")
        set_secure_file_permissions(dest)
        return RedirectResponse(
            url=f"/channels?msg={quote_plus(f'Saved YouTube token for {ch.slug}.')}",
            status_code=303,
        )

    @app.post("/channels/{slug}/auth/tiktok")
    def channel_auth_tiktok(slug: str, access_token: str = Form(...)):
        import json

        from agentpost.config import set_secure_file_permissions

        try:
            ch = pub_service.get_channel_by_slug(slug)
            dest = resolve_under_dir(
                settings.credentials_dir,
                ch.credentials_ref or f"{ch.slug}.json",
                label="credentials_ref",
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        token = access_token.strip()
        if not token:
            raise HTTPException(status_code=400, detail="TikTok access token must not be empty.")
        dest.write_text(json.dumps({"access_token": token}), encoding="utf-8")
        set_secure_file_permissions(dest)
        return RedirectResponse(
            url=f"/channels?msg={quote_plus(f'Saved TikTok credentials for {ch.slug}.')}",
            status_code=303,
        )

    @app.post("/auth/drive")
    async def auth_drive_upload(credentials_file: UploadFile = File(...)):
        import json

        from agentpost.config import set_secure_file_permissions
        from agentpost.sources.gdrive import DRIVE_READONLY_SCOPES
        from agentpost.web.auth import is_local_gui_allowed
        from agentpost.web.oauth_local import (
            parse_uploaded_json,
            run_cancelable_local_google_oauth,
            validate_client_secrets_json,
            validate_oauth_token_json,
            validate_service_account_json,
        )

        raw = await credentials_file.read()
        try:
            data = parse_uploaded_json(raw, label="Google Drive credentials")
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if data.get("type") == "service_account":
            try:
                client_email = validate_service_account_json(data)
            except ValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            dest = settings.credentials_dir / "gdrive_service_account.json"
            dest.write_text(json.dumps(data), encoding="utf-8")
            set_secure_file_permissions(dest)
            reminder = (
                f"Google Drive Service Account saved. Remember to share your Drive folder with "
                f"{client_email}."
            )
            return RedirectResponse(url=f"/channels?msg={quote_plus(reminder)}", status_code=303)

        if data.get("token") or data.get("refresh_token"):
            try:
                validate_oauth_token_json(data)
            except ValidationError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            dest = settings.credentials_dir / "gdrive_token.json"
            dest.write_text(json.dumps(data), encoding="utf-8")
            set_secure_file_permissions(dest)
            return RedirectResponse(
                url=f"/channels?msg={quote_plus('Google Drive OAuth token saved.')}",
                status_code=303,
            )

        if not is_local_gui_allowed(settings, desktop_mode=desktop_mode):
            raise HTTPException(
                status_code=400,
                detail="Local Google Drive OAuth requires desktop/local mode. "
                "Upload a Service Account JSON or pre-authorized gdrive_token.json instead.",
            )
        try:
            validate_client_secrets_json(data)
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        dest = settings.credentials_dir / "gdrive_token.json"
        job = auth_jobs.start(
            "drive_oauth",
            lambda cancel_ev: run_cancelable_local_google_oauth(
                data, DRIVE_READONLY_SCOPES, dest, cancel_event=cancel_ev
            ),
        )
        return RedirectResponse(url=f"/channels?job_id={job.id}", status_code=303)

    @app.post("/setup/playwright-install")
    def setup_playwright_install():
        from agentpost.adapters.youtube_pw import install_playwright_chromium
        from agentpost.web.auth import is_local_gui_allowed

        if not is_local_gui_allowed(settings, desktop_mode=desktop_mode):
            raise HTTPException(
                status_code=400,
                detail="Playwright browser installation is only available in local/desktop mode.",
            )
        job = auth_jobs.start(
            "playwright_install",
            lambda cancel_ev: install_playwright_chromium(cancel_event=cancel_ev),
            timeout_seconds=600.0,
        )
        return RedirectResponse(url=f"/channels?job_id={job.id}", status_code=303)

    @app.get("/jobs/{job_id}")
    def get_job_status(request: Request, job_id: str):
        job = auth_jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        accept = (request.headers.get("accept") or "").lower()
        if "application/json" in accept and "text/html" not in accept:
            return JSONResponse(
                {
                    "id": job.id,
                    "kind": job.kind,
                    "status": job.status,
                    "message": job.message,
                }
            )
        notice_cls = "notice notice--error" if job.status == "failed" else "notice"
        poll_attr = (
            f'hx-get="/jobs/{job.id}" hx-trigger="every 2s" hx-swap="outerHTML"'
            if job.status == "running"
            else ""
        )
        from markupsafe import escape

        cancel_btn = (
            f'<form method="post" action="/jobs/{job.id}/cancel" style="margin:0;display:inline;">'
            f'<input type="hidden" name="_csrf_token" value="{escape(csrf_token)}" />'
            '<button type="submit" class="btn-danger btn-xs">'
            "Cancel</button></form>"
            if job.status == "running"
            else '<a href="/channels" class="btn btn-secondary btn-xs">Refresh</a>'
        )
        html = (
            f'<div class="{notice_cls}" {poll_attr}>'
            f"<span><strong>{escape(job.kind)}</strong> ({escape(job.status)}): "
            f"{escape(job.message)}</span>{cancel_btn}</div>"
        )
        return HTMLResponse(html)

    @app.post("/jobs/{job_id}/cancel")
    def cancel_job_action(job_id: str):
        auth_jobs.cancel(job_id)
        return RedirectResponse(url=f"/channels?job_id={job_id}", status_code=303)

    @app.post("/settings/preferences")
    def save_preferences(
        timezone: str = Form(...),
        playwright_headless: str = Form(""),
    ):
        try:
            prefs_service.update(
                timezone=timezone,
                playwright_headless=playwright_headless.lower() in {"1", "true", "on", "yes"},
            )
            return RedirectResponse(
                url=f"/channels?msg={quote_plus('Workspace preferences saved.')}",
                status_code=303,
            )
        except ValidationError as exc:
            return RedirectResponse(
                url=f"/channels?msg={quote_plus(str(exc))}",
                status_code=303,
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
