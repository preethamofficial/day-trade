"""Shared API dependencies: database session, current user, CSRF and rate limits."""

from __future__ import annotations

from typing import Iterator, Optional

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from backend.auth import service as auth_service
from backend.config.settings import Settings
from backend.database.models import User
from backend.errors import RateLimitError
from backend.execution.engine import TradingEngine


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.db.session() as db:
        yield db


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def rate_limit(request: Request, key: str, limit: int, window_seconds: int) -> None:
    request.app.state.limiter.check(key, client_ip(request), limit, window_seconds)


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    settings: Settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie)
    if not token:
        header = request.headers.get("authorization") or ""
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
    user, _row = auth_service.user_from_token(db, settings, token)
    return user


def get_engine(request: Request, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)) -> TradingEngine:
    settings: Settings = request.app.state.settings
    return TradingEngine(db, user, settings, market_factory=request.app.state.market_factory)


def require_csrf_or_origin(request: Request) -> None:
    """Used only as documentation hook; the global middleware enforces this."""
    return None
