"""Broker connection lifecycle, status serialization and account sync."""

from __future__ import annotations

from datetime import timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.audit import service as audit_service
from backend.auth import security
from backend.config.settings import Settings
from backend.database.db import iso_utc, to_naive_utc
from backend.database.models import BrokerConnection, User
from backend.errors import AppError, BrokerError
from . import registry
from .angel_one import AngelOneAdapter
from .groww import GrowwAdapter


def get_connection(db: Session, user_id: int, broker: str) -> Optional[BrokerConnection]:
    return db.scalar(select(BrokerConnection).where(
        BrokerConnection.user_id == user_id, BrokerConnection.broker == broker))


def list_connections(db: Session, user_id: int) -> List[BrokerConnection]:
    return list(db.scalars(select(BrokerConnection).where(
        BrokerConnection.user_id == user_id)).all())


def effective_status(conn: Optional[BrokerConnection], settings: Settings) -> str:
    if conn is None:
        return "disconnected"
    if conn.status == "connected":
        if not conn.encrypted_token:
            return "disconnected"
        if conn.token_expires_at is not None:
            expires = conn.token_expires_at
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if expires <= settings.now():
                return "token_expired"
    return conn.status


def serialize_connection(conn: Optional[BrokerConnection], settings: Settings) -> Dict[str, Any]:
    status = effective_status(conn, settings)
    connected = status == "connected"
    return {
        "broker": conn.broker if conn else None,
        "status": status,
        "connected": connected,
        "account_ref": conn.account_ref if conn else None,
        "display_name": conn.display_name if conn else None,
        "account_verified": bool(conn and conn.last_verified_at is not None and connected),
        "last_sync_at": iso_utc(conn.last_sync_at) if conn else None,
        "last_verified_at": iso_utc(conn.last_verified_at) if conn else None,
        "token_issued_at": iso_utc(conn.token_issued_at) if conn else None,
        "token_expires_at": iso_utc(conn.token_expires_at) if conn else None,
        "last_error": conn.last_error if conn else None,
        "live_execution_enabled": False,
    }


def broker_cards(db: Session, user_id: int, settings: Settings) -> List[Dict[str, Any]]:
    cards: List[Dict[str, Any]] = []
    selected = None
    for item in registry.catalog(settings):
        card = dict(item)
        if item.get("supported"):
            conn = get_connection(db, user_id, item["key"])
            state = serialize_connection(conn, settings)
            card.update({
                "status": state["status"],
                "connected": state["connected"],
                "account_ref": state["account_ref"],
                "display_name": state["display_name"],
                "account_verified": state["account_verified"],
                "last_sync_at": state["last_sync_at"],
                "last_verified_at": state["last_verified_at"],
                "token_issued_at": state["token_issued_at"],
                "token_expires_at": state["token_expires_at"],
                "last_error": state["last_error"],
                "live_execution_enabled": False,
            })
        cards.append(card)
    return cards


def _mark_connected(conn: BrokerConnection, settings: Settings, profile: Dict[str, Any],
                    encrypted_token: str, expires_at, meta: Optional[Dict[str, Any]] = None) -> None:
    now = settings.now()
    conn.status = "connected"
    conn.account_ref = (str(profile.get("account_ref"))[:120] if profile.get("account_ref") else None)
    conn.display_name = (str(profile.get("display_name"))[:160] if profile.get("display_name") else None)
    conn.encrypted_token = encrypted_token
    conn.token_issued_at = to_naive_utc(now)
    conn.token_expires_at = to_naive_utc(expires_at)
    conn.last_verified_at = to_naive_utc(now)
    conn.last_sync_at = to_naive_utc(now)
    conn.last_error = None
    conn.api_status = "connected"
    conn.meta_json = security.redact_secrets(meta or {})


def _mark_error(conn: BrokerConnection, message: str, status: str = "error",
                clear_token: bool = True) -> None:
    conn.status = status
    conn.last_error = security.safe_error_message(Exception(message))
    conn.api_status = status
    if clear_token:
        conn.encrypted_token = None


def _commit_error_state(db: Session) -> None:
    """Persist failure status and audit rows before an exception rolls the session back."""
    try:
        db.commit()
    except Exception:
        db.rollback()


def connect_groww(db: Session, user: User, settings: Settings, access_token: str,
                  ip: Optional[str] = None) -> BrokerConnection:
    token = str(access_token or "").strip()
    if not token:
        raise AppError("Paste a Groww access token generated on the Groww Trading APIs page.",
                       "TOKEN_REQUIRED", 422)
    if len(token) > 4096 or any(ch.isspace() for ch in token):
        raise AppError("The Groww access token is not in the expected format.", "TOKEN_INVALID", 422)
    conn = get_connection(db, user.id, "groww")
    if conn is None:
        conn = BrokerConnection(user_id=user.id, broker="groww", status="pending", meta_json={})
        db.add(conn)
        db.flush()
    try:
        adapter = GrowwAdapter({"access_token": token}, settings)
        profile = adapter.verify_credentials()
        encrypted = registry.encrypt_for_storage(settings, {"access_token": token})
        _mark_connected(conn, settings, profile, encrypted, adapter.token_expiry(), {"auth_flow": "manual_token"})
    except BrokerError as exc:
        _mark_error(conn, exc.message, status="error", clear_token=True)
        audit_service.audit(db, user.id, "broker.connect_failed", "broker_connection", "groww",
                            {"broker": "groww", "error": exc.message}, ip=ip)
        _commit_error_state(db)
        raise exc.as_app_error()
    audit_service.audit(db, user.id, "broker.connected", "broker_connection", "groww",
                        {"broker": "groww", "account_ref": conn.account_ref}, ip=ip)
    audit_service.activity(db, user.id, "broker_connected",
                           "Groww account connected and verified by the broker API.", "success",
                           {"broker": "groww"})
    return conn


def build_angel_authorize(db: Session, user: User, settings: Settings) -> Dict[str, Any]:
    state = security.new_state_token()
    url = AngelOneAdapter.build_authorize_url(settings, state)
    return {"authorize_url": url, "state": state, "expires_in_seconds": 600}


def complete_angel_one(db: Session, user: User, settings: Settings, auth_token: str,
                       feed_token: Optional[str] = None, client_code: Optional[str] = None,
                       ip: Optional[str] = None) -> BrokerConnection:
    token = str(auth_token or "").strip()
    if not token:
        raise AppError("Angel One did not return an authorization token.", "TOKEN_MISSING", 400)
    conn = get_connection(db, user.id, "angel_one")
    if conn is None:
        conn = BrokerConnection(user_id=user.id, broker="angel_one", status="pending", meta_json={})
        db.add(conn)
        db.flush()
    try:
        creds = {"auth_token": token, "feed_token": str(feed_token or "").strip(),
                 "client_code": str(client_code or "").strip()}
        adapter = AngelOneAdapter(creds, settings, now_fn=settings.now)
        profile = adapter.verify_credentials()
        code = profile.get("account_ref") or creds.get("client_code") or ""
        if code:
            creds["client_code"] = str(code)
        encrypted = registry.encrypt_for_storage(settings, creds)
        _mark_connected(conn, settings, profile, encrypted, adapter.token_expiry(),
                        {"auth_flow": "oauth_redirect", "client_code": str(code)})
    except BrokerError as exc:
        _mark_error(conn, exc.message, status="error", clear_token=True)
        audit_service.audit(db, user.id, "broker.connect_failed", "broker_connection", "angel_one",
                            {"broker": "angel_one", "error": exc.message}, ip=ip)
        _commit_error_state(db)
        raise exc.as_app_error()
    audit_service.audit(db, user.id, "broker.connected", "broker_connection", "angel_one",
                        {"broker": "angel_one", "account_ref": conn.account_ref}, ip=ip)
    audit_service.activity(db, user.id, "broker_connected",
                           "Angel One account connected and verified by the broker API.", "success",
                           {"broker": "angel_one"})
    return conn


def disconnect(db: Session, user: User, settings: Settings, broker: str,
               ip: Optional[str] = None) -> Dict[str, Any]:
    conn = get_connection(db, user.id, broker)
    if conn is None:
        return {"broker": broker, "status": "disconnected", "remote_revoked": False}
    remote_revoked = False
    if conn.encrypted_token:
        try:
            adapter = registry.build_adapter(conn, settings)
            remote_revoked = bool(adapter.logout())
        except (BrokerError, AppError):
            remote_revoked = False
    conn.encrypted_token = None
    conn.status = "disconnected"
    conn.account_ref = None
    conn.display_name = None
    conn.token_expires_at = None
    conn.last_error = None
    conn.api_status = "disconnected"
    conn.meta_json = {}
    audit_service.audit(db, user.id, "broker.disconnected", "broker_connection", broker,
                        {"broker": broker, "remote_revoked": remote_revoked}, ip=ip)
    audit_service.activity(db, user.id, "broker_disconnected",
                           "%s disconnected on this platform." % broker.replace("_", " ").title(),
                           "warning", {"broker": broker, "remote_revoked": remote_revoked})
    return {
        "broker": broker, "status": "disconnected", "remote_revoked": remote_revoked,
        "note": (
            "The broker confirmed remote token revocation." if remote_revoked else
            "Local token deleted. Revoke the token in the broker's own portal if needed."
        ),
    }


def refresh_connection(db: Session, user: User, settings: Settings, broker: str,
                       ip: Optional[str] = None) -> BrokerConnection:
    conn = get_connection(db, user.id, broker)
    if conn is None or not conn.encrypted_token:
        raise BrokerError("Broker account is not connected.", "BROKER_NOT_CONNECTED", 409)
    try:
        adapter = registry.build_adapter(conn, settings)
        profile = adapter.verify_credentials()
    except AppError as exc:
        _mark_error(conn, exc.message, status="error", clear_token=True)
        _commit_error_state(db)
        raise BrokerError(exc.message, "BROKER_TOKEN_UNREADABLE", 409).as_app_error()
    except BrokerError as exc:
        if exc.code in ("BROKER_TOKEN_EXPIRED", "BROKER_AUTH", "BROKER_AUTH_REQUIRED"):
            _mark_error(conn, exc.message, status="token_expired", clear_token=True)
        else:
            conn.last_error = security.safe_error_message(Exception(exc.message))
        audit_service.audit(db, user.id, "broker.refresh_failed", "broker_connection", broker,
                            {"broker": broker, "error": exc.message}, ip=ip)
        _commit_error_state(db)
        raise exc.as_app_error()
    now = settings.now()
    conn.last_verified_at = to_naive_utc(now)
    conn.last_sync_at = to_naive_utc(now)
    conn.status = "connected"
    conn.last_error = None
    conn.account_ref = str(profile.get("account_ref") or conn.account_ref or "")[:120] or None
    conn.display_name = str(profile.get("display_name") or conn.display_name or "")[:160] or None
    audit_service.audit(db, user.id, "broker.synced", "broker_connection", broker,
                        {"broker": broker, "account_ref": conn.account_ref}, ip=ip)
    return conn


def fetch_account(db: Session, user: User, settings: Settings, broker: str,
                  ip: Optional[str] = None) -> Dict[str, Any]:
    conn = get_connection(db, user.id, broker)
    if conn is None or not conn.encrypted_token:
        raise BrokerError("Broker account is not connected.", "BROKER_NOT_CONNECTED", 409)
    try:
        adapter = registry.build_adapter(conn, settings)
        profile = adapter.fetch_profile()
        holdings = adapter.fetch_holdings()
        positions = adapter.fetch_positions()
        margins = adapter.fetch_margins()
    except AppError as exc:
        _mark_error(conn, exc.message, status="error", clear_token=True)
        _commit_error_state(db)
        raise BrokerError(exc.message, "BROKER_TOKEN_UNREADABLE", 409).as_app_error()
    except BrokerError as exc:
        if exc.code in ("BROKER_TOKEN_EXPIRED", "BROKER_AUTH", "BROKER_AUTH_REQUIRED"):
            _mark_error(conn, exc.message, status="token_expired", clear_token=True)
        else:
            conn.last_error = security.safe_error_message(Exception(exc.message))
        audit_service.audit(db, user.id, "broker.account_fetch_failed", "broker_connection", broker,
                            {"broker": broker, "error": exc.message}, ip=ip)
        _commit_error_state(db)
        raise exc.as_app_error()
    now = settings.now()
    conn.last_sync_at = to_naive_utc(now)
    conn.last_verified_at = to_naive_utc(now)
    conn.status = "connected"
    conn.last_error = None
    conn.account_ref = str(profile.get("account_ref") or conn.account_ref or "")[:120] or None
    conn.display_name = str(profile.get("display_name") or conn.display_name or "")[:160] or None
    return {
        "broker": broker,
        "fetched_at": iso_utc(now),
        "profile": {
            "account_ref": profile.get("account_ref"),
            "display_name": profile.get("display_name"),
            "email": profile.get("email"),
            "mobile": profile.get("mobile"),
            "exchanges": profile.get("exchanges"),
        },
        "holdings": holdings,
        "positions": positions,
        "margins": margins,
        "source": "broker API (read-only)",
    }


def selected_connection(db: Session, user_id: int, selected_broker: Optional[str]) -> Optional[BrokerConnection]:
    """Return the selected connected broker, otherwise the first connected broker."""
    if selected_broker:
        conn = get_connection(db, user_id, selected_broker)
        if conn and conn.encrypted_token and conn.status == "connected":
            return conn
    for key in ("groww", "angel_one"):
        conn = get_connection(db, user_id, key)
        if conn and conn.encrypted_token and conn.status == "connected":
            return conn
    return None
