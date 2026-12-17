"""Broker catalog, official connection flows and read-only account sync."""

from __future__ import annotations

import urllib.parse

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from backend.audit import service as audit_service
from backend.auth import security
from backend.auth import service as auth_service
from backend.brokers import registry
from backend.brokers import service as broker_service
from backend.brokers.angel_one import AngelOneAdapter
from backend.config.settings import Settings
from backend.database.models import User
from backend.errors import AppError, BrokerError, NotFoundError
from .deps import client_ip, get_current_user, get_db, get_settings, rate_limit
from .schemas import GrowwConnectRequest

router = APIRouter(prefix="/brokers", tags=["brokers"])


@router.get("")
def list_brokers(request: Request, db: Session = Depends(get_db),
                 settings: Settings = Depends(get_settings),
                 user: User = Depends(get_current_user)):
    from backend.portfolio.service import get_preference
    pref = get_preference(db, user.id)
    return {
        "brokers": broker_service.broker_cards(db, user.id, settings),
        "selected_broker": pref.selected_broker,
        "live_execution_enabled": False,
        "live_status_note": (
            "Account connections are verified through official broker APIs. "
            "Live order submission stays disabled pending compliance review."
        ),
    }


@router.post("/groww/connect")
def connect_groww(payload: GrowwConnectRequest, request: Request, db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings),
                  user: User = Depends(get_current_user)):
    rate_limit(request, "broker_connect", 10, 300)
    conn = broker_service.connect_groww(db, user, settings, payload.access_token, ip=client_ip(request))
    return {
        "broker": "groww",
        "connection": broker_service.serialize_connection(conn, settings),
        "message": "Groww verified the token. The account is connected for read-only data access.",
    }


@router.get("/angel-one/authorize")
def angel_one_authorize(request: Request,
                        db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
                        user: User = Depends(get_current_user)):
    rate_limit(request, "broker_connect", 10, 300)
    if not settings.angel_one_api_key:
        raise BrokerError(
            "Angel One is not configured on this server. Set ANGEL_ONE_API_KEY to enable the official login redirect.",
            "BROKER_NOT_CONFIGURED", 409,
        ).as_app_error()
    state = security.new_state_token()
    url = AngelOneAdapter.build_authorize_url(settings, state)
    from fastapi.responses import JSONResponse
    resp = JSONResponse({
        "authorize_url": url, "state": state, "expires_in_seconds": 600,
        "note": "Sign in on the official Angel One page. This app never sees your password, PIN or TOTP.",
    })
    resp.set_cookie(
        key=settings.oauth_state_cookie, value=state, max_age=600, httponly=True,
        secure=settings.cookie_secure, samesite="lax", path="/api/brokers/angel-one",
    )
    return resp


@router.get("/angel-one/callback")
def angel_one_callback(request: Request, auth_token: str = "", feed_token: str = "",
                       client_code: str = "", state: str = "",
                       db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Official Angel One redirect target. Tokens stay in the server-to-server leg and encrypted storage."""
    def _redirect(**params):
        query = urllib.parse.urlencode(params)
        return RedirectResponse(url="/?" + query, status_code=303)

    cookie_state = request.cookies.get(settings.oauth_state_cookie) or ""
    if not state or not cookie_state or state != cookie_state:
        return _redirect(broker="angel_one", status="error", reason="INVALID_STATE")
    token = request.cookies.get(settings.session_cookie)
    try:
        user, _row = auth_service.user_from_token(db, settings, token)
    except AppError:
        return _redirect(broker="angel_one", status="error", reason="SIGN_IN_REQUIRED")
    if not auth_token:
        audit_service.audit(db, user.id, "broker.connect_failed", "broker_connection", "angel_one",
                            {"broker": "angel_one", "error": "TOKEN_MISSING"}, ip=client_ip(request))
        resp = _redirect(broker="angel_one", status="error", reason="TOKEN_MISSING")
        resp.delete_cookie(settings.oauth_state_cookie, path="/api/brokers/angel-one")
        return resp
    try:
        broker_service.complete_angel_one(db, user, settings, auth_token, feed_token, client_code,
                                          ip=client_ip(request))
    except AppError as exc:
        resp = _redirect(broker="angel_one", status="error", reason=exc.code)
        resp.delete_cookie(settings.oauth_state_cookie, path="/api/brokers/angel-one")
        return resp
    resp = _redirect(broker="angel_one", status="connected")
    resp.delete_cookie(settings.oauth_state_cookie, path="/api/brokers/angel-one")
    return resp


@router.post("/{broker}/disconnect")
def disconnect_broker(broker: str, request: Request, db: Session = Depends(get_db),
                      settings: Settings = Depends(get_settings),
                      user: User = Depends(get_current_user)):
    rate_limit(request, "broker_action", 20, 300)
    if broker not in registry.ADAPTERS:
        raise NotFoundError("Broker is not supported.", "BROKER_UNSUPPORTED")
    return broker_service.disconnect(db, user, settings, broker, ip=client_ip(request))


@router.post("/{broker}/refresh")
def refresh_broker(broker: str, request: Request, db: Session = Depends(get_db),
                   settings: Settings = Depends(get_settings),
                   user: User = Depends(get_current_user)):
    rate_limit(request, "broker_action", 20, 300)
    if broker not in registry.ADAPTERS:
        raise NotFoundError("Broker is not supported.", "BROKER_UNSUPPORTED")
    conn = broker_service.refresh_connection(db, user, settings, broker, ip=client_ip(request))
    return {"broker": broker, "connection": broker_service.serialize_connection(conn, settings),
            "message": "Account verified and synchronized with the broker API."}


@router.get("/{broker}/account")
def broker_account(broker: str, request: Request, db: Session = Depends(get_db),
                   settings: Settings = Depends(get_settings),
                   user: User = Depends(get_current_user)):
    rate_limit(request, "broker_read", 30, 60)
    if broker not in registry.ADAPTERS:
        raise NotFoundError("Broker is not supported.", "BROKER_UNSUPPORTED")
    return broker_service.fetch_account(db, user, settings, broker, ip=client_ip(request))
