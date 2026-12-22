"""FastAPI application entrypoint for BookMyShow 24/7 Ticket Availability Monitor."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api import auth, discovery, settings as settings_api, system, watches
from backend.config import BASE_DIR, get_settings
from backend.database import dispose_db, init_db
from backend.logging_config import configure_logging
from backend.monitors.fetcher import configure_rate_limiter
from backend.scheduler import init_scheduler

logger = logging.getLogger(__name__)
FRONTEND_DIR = BASE_DIR / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cfg = get_settings()
    cfg.ensure_dirs()

    extra_secrets = [
        cfg.smtp_password,
        cfg.ntfy_token,
        cfg.dashboard_password,
        cfg.secret_key,
    ]
    configure_logging(
        log_file=cfg.log_file,
        level=cfg.log_level,
        tz_name=cfg.timezone,
        extra_secrets=extra_secrets,
    )

    if cfg.dashboard_auth_enabled:
        pw, is_ephemeral = cfg.effective_dashboard_password()
        if is_ephemeral:
            logger.warning(
                "DASHBOARD_PASSWORD is not set in .env! Generated a temporary login password for user '%s': %s "
                "(Set DASHBOARD_PASSWORD in .env for persistent access.)",
                cfg.dashboard_username,
                pw,
            )

    init_db(cfg.database_url)
    configure_rate_limiter(cfg.min_request_gap)

    scheduler = init_scheduler(timezone_name=cfg.timezone)
    if cfg.scheduler_enabled:
        scheduler.start()
    else:
        logger.info("Background scheduler disabled via configuration.")

    logger.info("%s ready on http://%s:%s (timezone=%s)", cfg.app_name, cfg.host, cfg.port, cfg.timezone)
    try:
        yield
    finally:
        scheduler.shutdown()
        dispose_db()
        logger.info("%s shut down cleanly.", cfg.app_name)


def create_app() -> FastAPI:
    cfg = get_settings()
    app = FastAPI(
        title=cfg.app_name,
        description="24/7 BookMyShow Ticket Availability Monitor with ntfy & SMTP alerts",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    app.include_router(auth.router)
    app.include_router(system.router)
    app.include_router(watches.router)
    app.include_router(discovery.router)
    app.include_router(settings_api.router)

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(str(FRONTEND_DIR / "index.html"))

        @app.get("/style.css", include_in_schema=False)
        def serve_css() -> FileResponse:
            return FileResponse(str(FRONTEND_DIR / "style.css"), media_type="text/css")

        @app.get("/app.js", include_in_schema=False)
        def serve_js() -> FileResponse:
            return FileResponse(str(FRONTEND_DIR / "app.js"), media_type="application/javascript")

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    c = get_settings()
    uvicorn.run("backend.main:app", host=c.host, port=c.port, reload=False)
