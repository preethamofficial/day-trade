"""Authentication and profile routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.audit import service as audit_service
from backend.auth import security
from backend.auth import service as auth_service
from backend.auth.rate_limit import RateLimiter
from backend.config.settings import Settings
from backend.database.db import iso_utc, to_naive_utc
from backend.database.models import User
from backend.errors import AppError
from .deps import client_ip, get_current_user, get_db, get_settings, rate_limit
from .schemas import LoginRequest, ProfileUpdateRequest, RegisterRequest

router = APIRouter(prefix="/auth", tags=["auth"])


def _user_dict(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "created_at": iso_utc(user.created_at),
    }


def _set_auth_cookies(response: Response, settings: Settings, token: str, csrf: str) -> None:
    max_age = int(settings.session_ttl_hours * 3600)
    response.set_cookie(
        key=settings.session_cookie, value=token, max_age=max_age, httponly=True,
        secure=settings.cookie_secure, samesite=settings.cookie_samesite, path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie, value=csrf, max_age=max_age, httponly=False,
        secure=settings.cookie_secure, samesite=settings.cookie_samesite, path="/",
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.session_cookie, path="/")
    response.delete_cookie(settings.csrf_cookie, path="/")


@router.post("/register")
def register(payload: RegisterRequest, request: Request, response: Response,
             db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    rate_limit(request, "register", 5, 3600)
    user = auth_service.register_user(db, settings, payload.email, payload.name, payload.password,
                                      ip=client_ip(request))
    token, _row, csrf = auth_service.create_login_session(
        db, settings, user, user_agent=request.headers.get("user-agent"))
    audit_service.audit(db, user.id, "auth.register", "user", str(user.id), {}, ip=client_ip(request))
    _set_auth_cookies(response, settings, token, csrf)
    return {"user": _user_dict(user), "csrf_token": csrf}


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response,
          db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    rate_limit(request, "login", 10, 300)
    user = auth_service.authenticate(db, payload.email, payload.password)
    if user is None:
        audit_service.audit(db, None, "auth.login_failed", "user", None,
                            {"email": payload.email[:120]}, ip=client_ip(request))
        db.commit()
        raise AppError("Email or password is incorrect.", "INVALID_CREDENTIALS", 401)
    token, _row, csrf = auth_service.create_login_session(
        db, settings, user, user_agent=request.headers.get("user-agent"))
    audit_service.audit(db, user.id, "auth.login", "user", str(user.id), {}, ip=client_ip(request))
    _set_auth_cookies(response, settings, token, csrf)
    return {"user": _user_dict(user), "csrf_token": csrf}


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db),
           settings: Settings = Depends(get_settings), user: User = Depends(get_current_user)):
    token = request.cookies.get(settings.session_cookie)
    if token:
        auth_service.revoke_login_session(db, settings, token)
    audit_service.audit(db, user.id, "auth.logout", "user", str(user.id), {}, ip=client_ip(request))
    _clear_auth_cookies(response, settings)
    return {"ok": True}


@router.get("/me")
def me(request: Request, response: Response, user: User = Depends(get_current_user),
       settings: Settings = Depends(get_settings)):
    csrf = request.cookies.get(settings.csrf_cookie)
    if not csrf:
        csrf = security.new_csrf_token()
        response.set_cookie(
            key=settings.csrf_cookie, value=csrf, max_age=int(settings.session_ttl_hours * 3600),
            httponly=False, secure=settings.cookie_secure, samesite=settings.cookie_samesite, path="/",
        )
    return {"user": _user_dict(user), "csrf_token": csrf}


@router.patch("/profile")
def update_profile(payload: ProfileUpdateRequest, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    clean_name = " ".join(payload.name.split())
    if len(clean_name) < 2:
        raise AppError("Name must be at least 2 characters.", "INVALID_NAME", 422)
    user.name = clean_name
    db.flush()
    audit_service.audit(db, user.id, "profile.updated", "user", str(user.id), {"name": clean_name},
                        ip=client_ip(request))
    return {"user": _user_dict(user)}
