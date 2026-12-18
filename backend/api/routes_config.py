"""User investment and risk configuration with backend validation and audit trail."""

from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.audit import service as audit_service
from backend.brokers import registry
from backend.config.settings import Settings
from backend.database.db import iso_utc, to_naive_utc
from backend.database.models import ConfigAudit, Order, TradingSession, User
from backend.errors import AppError, ConflictError
from backend.portfolio import service as portfolio
from backend.portfolio.service import get_preference, open_positions
from backend.risk.service import (
    DEFAULT_USER_CONFIG, HARD_LIMITS, SUPPORTED_MODES, SUPPORTED_STYLES, config_with_derived,
    preference_config, validate_user_config,
)
from .deps import client_ip, get_current_user, get_db, get_settings, rate_limit
from .schemas import ConfigUpdateRequest

router = APIRouter(prefix="/config", tags=["config"])

_EDITABLE_KEYS = [k for k in DEFAULT_USER_CONFIG if k not in ("market", "currency", "kill_switch_equity_inr")]


def _config_payload(pref) -> Dict[str, Any]:
    config = config_with_derived(preference_config(pref))
    return {
        "config": config,
        "mode": pref.mode,
        "selected_broker": pref.selected_broker,
        "paper": True,
        "config_version": pref.config_version,
        "updated_at": iso_utc(pref.updated_at),
        "hard_limits": HARD_LIMITS,
        "supported_modes": list(SUPPORTED_MODES),
        "supported_styles": list(SUPPORTED_STYLES),
        "supported_markets": ["india"],
        "live_execution_enabled": False,
        "note": (
            "Limits are validated on the server. The user can make them stricter, not wider than the "
            "Version 3 policy. Every change is recorded in the configuration audit trail."
        ),
    }


@router.get("")
def get_config(request: Request, db: Session = Depends(get_db),
               user: User = Depends(get_current_user)):
    pref = get_preference(db, user.id)
    return _config_payload(pref)


@router.put("")
def update_config(payload: ConfigUpdateRequest, request: Request, db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings),
                  user: User = Depends(get_current_user)):
    rate_limit(request, "config_update", 40, 300)
    pref = get_preference(db, user.id)
    updates = payload.model_dump(exclude_unset=True)
    requested_mode = updates.pop("mode", None)
    requested_broker = updates.pop("selected_broker", None)
    before_config = preference_config(pref)
    candidate = dict(before_config)
    for key, value in updates.items():
        if value is not None:
            candidate[key] = value
    clean = validate_user_config(candidate)

    new_mode = pref.mode if requested_mode is None else str(requested_mode).strip().lower()
    if new_mode not in SUPPORTED_MODES:
        raise AppError("mode must be one of: %s." % ", ".join(SUPPORTED_MODES), "CONFIG_INVALID", 422)
    new_broker = pref.selected_broker
    if requested_broker is not None:
        key = str(requested_broker).strip().lower()
        if key not in registry.ADAPTERS:
            raise AppError("selected_broker must be groww or angel_one.", "CONFIG_INVALID", 422)
        new_broker = key

    summary: List[str] = []
    for key in _EDITABLE_KEYS:
        old = before_config.get(key)
        new = clean.get(key)
        if isinstance(old, float) or isinstance(new, float):
            changed = abs(float(old or 0) - float(new or 0)) > 1e-9
        else:
            changed = old != new
        if changed:
            summary.append("%s: %s -> %s" % (key, old, new))
    if pref.mode != new_mode:
        summary.append("mode: %s -> %s" % (pref.mode, new_mode))
    if pref.selected_broker != new_broker:
        summary.append("selected_broker: %s -> %s" % (pref.selected_broker, new_broker))
    if not summary:
        return {**_config_payload(pref), "changed": False, "changes": []}

    capital_changed = abs(float(clean["max_capital_inr"]) - float(before_config["max_capital_inr"])) > 1e-9
    if capital_changed:
        if open_positions(db, user.id):
            raise ConflictError("Close all open positions before changing total capital.",
                                "CAPITAL_CHANGE_BLOCKED")
        now_ist = settings.now().astimezone(portfolio.IST)
        start = to_naive_utc(now_ist.replace(hour=0, minute=0, second=0, microsecond=0))
        today_orders = db.scalar(select(func.count(Order.id)).where(
            Order.user_id == user.id, Order.created_at >= start)) or 0
        if today_orders:
            raise ConflictError(
                "Total capital cannot change after orders were placed today. Change it on a fresh trading day.",
                "CAPITAL_CHANGE_BLOCKED",
            )
        account = portfolio.get_or_create_account(db, user.id, settings, pref)
        cap = round(float(clean["max_capital_inr"]), 2)
        account.starting_cash_inr = cap
        account.cash_inr = cap
        account.day_start_equity_inr = cap
        account.peak_equity_inr = cap
        account.realized_gross_today_inr = 0.0
        account.charges_today_inr = 0.0
        account.realized_gross_cumulative_inr = 0.0
        account.charges_cumulative_inr = 0.0

    simulation_changed = bool(clean.get("simulation_mode")) != bool(before_config.get("simulation_mode"))
    if new_mode != "automation" or simulation_changed or (new_broker and new_broker != pref.selected_broker):
        rows = db.scalars(select(TradingSession).where(
            TradingSession.user_id == user.id, TradingSession.status == "active")).all()
        for row in rows:
            row.status = "revoked"
            row.stopped_at = to_naive_utc(settings.now())
            row.stop_reason = "MODE_CHANGED" if new_mode != "automation" else "BROKER_CHANGED"
            audit_service.activity(db, user.id, "automation_stopped",
                                   "Active session revoked because the mode or broker changed.", "warning",
                                   {"session_id": row.id})

    before = {
        "config": config_with_derived(before_config), "mode": pref.mode,
        "selected_broker": pref.selected_broker,
    }
    after = {"config": config_with_derived(clean), "mode": new_mode, "selected_broker": new_broker}
    pref.config_json = clean
    pref.mode = new_mode
    pref.selected_broker = new_broker
    pref.config_version = int(pref.config_version or 0) + 1
    pref.updated_at = to_naive_utc(settings.now())
    db.add(ConfigAudit(
        user_id=user.id, changed_at=to_naive_utc(settings.now()), changed_by=user.name,
        version=pref.config_version, before_json=before, after_json=after, summary=summary,
    ))
    audit_service.audit(db, user.id, "config.updated", "trading_preference", str(pref.id),
                        {"version": pref.config_version, "changes": summary}, ip=client_ip(request))
    audit_service.activity(db, user.id, "config_updated",
                           "Configuration updated (version %d): %s." % (pref.config_version, "; ".join(summary)),
                           "info", {"version": pref.config_version, "changes": summary})
    db.flush()
    return {**_config_payload(pref), "changed": True, "changes": summary}


@router.get("/audit")
def config_audit(request: Request, db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    rows = db.scalars(select(ConfigAudit).where(ConfigAudit.user_id == user.id)
                      .order_by(ConfigAudit.id.desc()).limit(100)).all()
    return {"items": [{
        "id": r.id, "version": r.version, "changed_at": iso_utc(r.changed_at),
        "changed_by": r.changed_by, "summary": r.summary or [],
        "before": r.before_json or {}, "after": r.after_json or {},
    } for r in rows]}
