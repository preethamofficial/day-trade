"""User registration, login, logout and session lookup."""

from __future__ import annotations

import re
from datetime import timedelta, timezone
from typing import Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config.settings import Settings
from backend.database.db import to_naive_utc, from_naive_utc, utcnow
from backend.database.models import AuditLog, User, UserSession
from backend.errors import AppError, AuthError, ConflictError
from backend.audit import service as audit_service
from . import security

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def normalize_email(email: str) -> str:
    value = str(email or "").strip().lower()
    if not _EMAIL_RE.match(value) or len(value) > 254:
        raise AppError("Enter a valid email address.", "INVALID_EMAIL", 422)
    return value


def register_user(db: Session, settings: Settings, email: str, name: str, password: str,
                  ip: Optional[str] = None) -> User:
    clean_email = normalize_email(email)
    clean_name = " ".join(str(name or "").split())
    if not clean_name or len(clean_name) < 2 or len(clean_name) > 80:
        raise AppError("Name must be 2 to 80 characters.", "INVALID_NAME", 422)
    existing = db.scalar(select(User).where(User.email == clean_email))
    if existing is not None:
        raise ConflictError("An account with this email already exists.", "EMAIL_TAKEN")
    user = User(email=clean_email, name=clean_name, password_hash=security.hash_password(password))
    db.add(user)
    db.flush()
    audit_service.audit(db, user.id, "user.registered", "user", str(user.id),
                        {"email": clean_email}, ip=ip)
    return user


def authenticate(db: Session, email: str, password: str) -> Optional[User]:
    try:
        clean_email = normalize_email(email)
    except AppError:
        return None
    user = db.scalar(select(User).where(User.email == clean_email))
    if user is None or not user.is_active:
        # Run a dummy hash check so timing does not reveal whether the email exists.
        security.verify_password(password, "$2b$12$" + "a" * 53)
        return None
    if not security.verify_password(password, user.password_hash):
        return None
    return user


def create_login_session(db: Session, settings: Settings, user: User,
                         user_agent: Optional[str] = None) -> Tuple[str, UserSession, str]:
    jti = security.new_jti()
    now = settings.now().astimezone(timezone.utc)
    expires = now + timedelta(hours=settings.session_ttl_hours)
    row = UserSession(user_id=user.id, jti=jti, expires_at=to_naive_utc(expires),
                      user_agent=(user_agent or "")[:255] or None)
    db.add(row)
    db.flush()
    token = security.create_access_token(user.id, jti, settings.secret_key or "", expires, now=now)
    csrf = security.new_csrf_token()
    return token, row, csrf


def revoke_login_session(db: Session, settings: Settings, token: str) -> None:
    try:
        payload = security.decode_access_token(token, settings.secret_key or "", now=settings.now())
    except AppError:
        return
    row = db.scalar(select(UserSession).where(UserSession.jti == payload.get("jti", "")))
    if row is not None and row.revoked_at is None:
        row.revoked_at = to_naive_utc(settings.now())


def user_from_token(db: Session, settings: Settings, token: Optional[str]) -> Tuple[User, UserSession]:
    if not token:
        raise AuthError("Sign in to continue.")
    try:
        payload = security.decode_access_token(token, settings.secret_key or "", now=settings.now())
    except AppError as exc:
        raise AuthError(exc.message, exc.code)
    try:
        user_id = int(payload.get("sub", ""))
    except (TypeError, ValueError):
        raise AuthError("Invalid session. Sign in again.", "SESSION_INVALID")
    row = db.scalar(select(UserSession).where(UserSession.jti == str(payload.get("jti", ""))))
    if row is None or row.user_id != user_id or row.revoked_at is not None:
        raise AuthError("Session is no longer valid. Sign in again.", "SESSION_REVOKED")
    expires = from_naive_utc(row.expires_at)
    if expires is None or expires <= settings.now():
        raise AuthError("Session expired. Sign in again.", "SESSION_EXPIRED")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthError("Account is not available.", "ACCOUNT_DISABLED")
    return user, row


def revoke_all_user_sessions(db: Session, user_id: int) -> int:
    rows = db.scalars(select(UserSession).where(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None))).all()
    now = utcnow()
    for row in rows:
        row.revoked_at = now
    return len(rows)


__all__ = [
    "normalize_email", "register_user", "authenticate", "create_login_session",
    "revoke_login_session", "user_from_token", "revoke_all_user_sessions",
]
