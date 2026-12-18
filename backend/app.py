"""FastAPI application factory: API, security middleware, static frontend and startup safety."""

from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

from backend.api import routes_auth, routes_brokers, routes_config, routes_reports, routes_trading
from backend.auth.rate_limit import DatabaseRateLimiter
from backend.auth.security import install_log_redaction
from backend.config.settings import Settings
from backend.database.db import Database
from backend.errors import AppError, BrokerError
from backend.execution.engine import disarm_all_sessions
from backend.execution.worker import AutomationWorker

LOGGER = logging.getLogger("trader_platform")
_CSRF_EXEMPT = {"/api/auth/login", "/api/auth/register"}
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_BODY_BYTES = 2 * 1024 * 1024


def _error(status: int, code: str, message: str, details=None) -> JSONResponse:
    return JSONResponse(status_code=status, content={
        "error": {"code": code, "message": message, "details": details or {}}
    })


def create_app(settings: Optional[Settings] = None, database: Optional[Database] = None,
               market_factory=None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate_production()
    settings.ensure_keys()
    install_log_redaction()
    db = database or Database(settings.effective_database_url)
    db.create_all()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # A restart must never resume live or automated trading.
        with app.state.db.session() as session:
            app.state.disarmed_sessions = disarm_all_sessions(session, app.state.settings)
        worker = AutomationWorker(app)
        app.state.worker = worker
        worker.start()
        try:
            yield
        finally:
            worker.stop()
            app.state.db.dispose()

    app = FastAPI(
        title="Day Trader Platform API", version="1.0.0", docs_url=None, redoc_url=None,
        openapi_url=None, lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.market_factory = market_factory
    app.state.limiter = DatabaseRateLimiter(db.engine, enabled=settings.rate_limit_enabled)
    app.state.disarmed_sessions = 0

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        path = request.url.path
        if settings.is_production and path != "/api/health":
            forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
            if request.url.scheme != "https" and forwarded != "https":
                if path.startswith("/api/"):
                    return _error(400, "HTTPS_REQUIRED", "HTTPS is required in production.")
                host = request.headers.get("host") or ""
                query = ("?" + request.url.query) if request.url.query else ""
                return RedirectResponse(url="https://%s%s%s" % (host, path, query), status_code=308)
        if request.method not in _SAFE_METHODS and path.startswith("/api/"):
            try:
                length = int(request.headers.get("content-length") or 0)
            except ValueError:
                length = 0
            if length > MAX_BODY_BYTES:
                return _error(413, "REQUEST_TOO_LARGE", "Request body is too large.")
            origin = request.headers.get("origin")
            if origin:
                expected = settings.allow_origin or (
                    "%s://%s" % (request.url.scheme, request.headers.get("host", "")))
                if origin.rstrip("/") != expected.rstrip("/"):
                    return _error(403, "ORIGIN_NOT_ALLOWED", "Request origin is not allowed.")
            if path not in _CSRF_EXEMPT:
                cookie = request.cookies.get(settings.csrf_cookie) or ""
                header = request.headers.get("x-csrf-token") or ""
                if not cookie or not header or not secrets.compare_digest(cookie, header):
                    return _error(403, "CSRF_FAILED", "Missing or invalid CSRF token. Reload the page and try again.")
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault("Cache-Control", "no-store")
        if settings.is_production:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'",
        )
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    @app.exception_handler(BrokerError)
    async def broker_error_handler(_request: Request, exc: BrokerError):
        err = exc.as_app_error()
        return JSONResponse(status_code=err.status_code, content=err.to_dict())

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_request: Request, exc: RequestValidationError):
        # Never echo request input: it can contain passwords or broker tokens.
        safe = []
        for item in exc.errors():
            loc = [str(x) for x in item.get("loc", []) if x not in ("body", "query", "path")]
            safe.append({"field": ".".join(loc) or "request", "message": str(item.get("msg", "invalid")),
                         "type": str(item.get("type", "invalid"))})
        return _error(422, "VALIDATION_ERROR", "Some fields are invalid.", {"fields": safe[:12]})

    @app.exception_handler(IntegrityError)
    async def integrity_handler(_request: Request, _exc: IntegrityError):
        return _error(409, "DATA_CONFLICT", "The request conflicts with existing data.")

    @app.exception_handler(Exception)
    async def unhandled_handler(_request: Request, exc: Exception):
        LOGGER.error("Unhandled application error: %s", type(exc).__name__)
        return _error(500, "INTERNAL_ERROR", "The server could not complete the request.")

    @app.get("/api/health")
    def health():
        s: Settings = app.state.settings
        db_ok = True
        try:
            with app.state.db.engine.connect() as conn:
                from sqlalchemy import text
                conn.execute(text("SELECT 1"))
        except Exception:
            db_ok = False
        worker = getattr(app.state, "worker", None)
        return {
            "status": "ok" if db_ok else "degraded",
            "app": s.app_name,
            "version": "1.0.0",
            "environment": s.environment,
            "live_execution_enabled": False,
            "live_orders_allowed": False,
            "paper_only": True,
            "monitoring": {
                "database": "ok" if db_ok else "error",
                "rate_limiter": "database" if s.rate_limit_enabled else "disabled",
                "automation": worker.snapshot() if worker is not None else {
                    "enabled": bool(s.automation_loop_enabled), "running": False,
                    "interval_seconds": s.automation_loop_interval_seconds,
                },
            },
        }

    app.include_router(routes_auth.router, prefix="/api")
    app.include_router(routes_brokers.router, prefix="/api")
    app.include_router(routes_config.router, prefix="/api")
    app.include_router(routes_trading.router, prefix="/api")
    app.include_router(routes_reports.router, prefix="/api")

    dist = Path(settings.frontend_dist) if settings.frontend_dist else None
    index = dist / "index.html" if dist else None
    if dist and index and index.exists():
        assets = dist / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

        @app.get("/{full_path:path}")
        def spa(full_path: str):
            if full_path.startswith("api/"):
                return _error(404, "NOT_FOUND", "API route not found.")
            if full_path and dist is not None:
                candidate = (dist / full_path).resolve()
                try:
                    candidate.relative_to(dist.resolve())
                except ValueError:
                    candidate = None
                if candidate is not None and candidate.is_file():
                    return FileResponse(str(candidate))
            return FileResponse(str(index), media_type="text/html")
    else:
        @app.get("/")
        def root_placeholder():
            return {
                "name": "Day Trader Platform",
                "status": "frontend_not_built",
                "message": "Build frontend/ with npm install and npm run build, or run the Vite dev server.",
                "api_health": "/api/health",
            }

    return app
