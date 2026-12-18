"""User configuration validation and V3 risk checks.

The hard Version 3 India limits stay in force: INR 5,000 maximum capital,
10 slots, INR 500 per slot including estimated charges, 20 percent maximum
stop-loss, INR 1,000 daily loss limit and a kill switch at or above INR 4,000
equity. The user may choose stricter values. The backend validates every
change and writes an audit trail. The frontend is never trusted for limits.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from trader_core import charges as charges_core
from trader_core.india_v3 import (
    DAILY_LOSS_LIMIT_INR, KILL_SWITCH_EQUITY_INR, MAX_CAPITAL_INR, MAX_PER_SLOT_INR,
    MAX_SLOTS, STOP_LOSS_PCT, IndiaV3Error, PortfolioGuard, allocate_slot, default_plan,
    validate_plan,
)

from backend.database.db import utcnow
from backend.database.models import Order, OrderProposal, Position, RiskEvent, TradingPreference
from backend.errors import AppError

SUPPORTED_MODES = ("analysis", "approval", "automation")
SUPPORTED_STYLES = ("intraday_breakout",)
SUPPORTED_MARKETS = ("india",)

DEFAULT_USER_CONFIG: Dict[str, Any] = {
    "market": "india",
    "currency": "INR",
    "trading_style": "intraday_breakout",
    "max_capital_inr": 5000.0,
    "max_slots": 10,
    "max_per_slot_inr": 500.0,
    "max_trades_per_day": 10,
    "max_orders_per_day": 20,
    "trading_start": "09:30",
    "trading_end": "15:15",
    "no_new_entries_after": "14:30",
    "stop_loss_pct": 20.0,
    "take_profit_pct": 3.0,
    "daily_loss_limit_inr": 1000.0,
    "max_drawdown_pct": 20.0,
    "max_exposure_inr": 5000.0,
    "max_holding_minutes": 120,
    "min_reward_risk": 1.0,
    "allow_leverage": False,
    "allow_fno": False,
    "allow_short": False,
    "allow_options": False,
    "allow_margin": False,
    "forced_trades": False,
    "simulation_mode": False,
}

HARD_LIMITS: Dict[str, Any] = {
    "max_capital_inr": {"min": 4000.0, "max": MAX_CAPITAL_INR, "step": 100.0},
    "max_slots": {"min": 1, "max": MAX_SLOTS},
    "max_per_slot_inr": {"min": 25.0, "max": MAX_PER_SLOT_INR, "step": 5.0},
    "max_trades_per_day": {"min": 1, "max": 20},
    "max_orders_per_day": {"min": 1, "max": 40},
    "stop_loss_pct": {"min": 0.5, "max": STOP_LOSS_PCT, "step": 0.5},
    "take_profit_pct": {"min": 0.5, "max": 25.0, "step": 0.25},
    "daily_loss_limit_inr": {"min": 1.0, "max": DAILY_LOSS_LIMIT_INR, "step": 50.0},
    "max_drawdown_pct": {"min": 1.0, "max": 20.0, "step": 0.5},
    "max_exposure_inr": {"min": 500.0, "max": MAX_CAPITAL_INR, "step": 100.0},
    "max_holding_minutes": {"min": 1, "max": 390},
    "min_reward_risk": {"min": 1.0, "max": 5.0, "step": 0.1},
    "kill_switch_equity_floor_inr": KILL_SWITCH_EQUITY_INR,
    "paper_only": True,
    "live_execution_enabled": False,
    "no_leverage": True,
    "no_fno": True,
    "no_short_selling": True,
}


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _num(clean: Dict[str, Any], key: str, lo: float, hi: float) -> None:
    val = clean.get(key)
    if not _is_num(val):
        raise AppError("%s must be a number." % key, "CONFIG_INVALID", 422)
    val = float(val)
    if val < lo or val > hi:
        raise AppError("%s must be between %s and %s." % (key, lo, hi), "CONFIG_INVALID", 422)
    clean[key] = val


def _int(clean: Dict[str, Any], key: str, lo: int, hi: int) -> None:
    val = clean.get(key)
    if isinstance(val, bool) or not isinstance(val, (int, float)) or int(val) != val:
        raise AppError("%s must be a whole number." % key, "CONFIG_INVALID", 422)
    val = int(val)
    if val < lo or val > hi:
        raise AppError("%s must be between %d and %d." % (key, lo, hi), "CONFIG_INVALID", 422)
    clean[key] = val


def _minutes(hhmm: str) -> int:
    hh, mm = hhmm.split(":")
    return int(hh) * 60 + int(mm)


def build_plan(config: Dict[str, Any], broker: str = "groww") -> Dict[str, Any]:
    """Translate user configuration to the Version 3 plan and validate its hard limits."""
    cap = float(config["max_capital_inr"])
    drawdown = float(config["max_drawdown_pct"])
    kill_switch = round(cap * (1.0 - drawdown / 100.0), 2)
    raw = default_plan()
    raw.update({
        "broker": "groww",  # limit validation only; execution broker is tracked separately
        "paper": True,
        "max_capital_inr": cap,
        "max_slots": int(config["max_slots"]),
        "max_per_slot_inr": float(config["max_per_slot_inr"]),
        "stop_loss_pct": float(config["stop_loss_pct"]),
        "daily_loss_limit_inr": float(config["daily_loss_limit_inr"]),
        "kill_switch_equity_inr": kill_switch,
        "entry_start": config["trading_start"],
        "no_entries_after": config["no_new_entries_after"],
        "flat_by": config["trading_end"],
        "max_trades_per_day": int(config["max_trades_per_day"]),
        "max_orders_per_day": int(config["max_orders_per_day"]),
        "min_reward_risk": float(config["min_reward_risk"]),
        "automation": "bounded",
    })
    try:
        plan, _warnings = validate_plan(raw)
    except IndiaV3Error as exc:
        raise AppError(str(exc), "CONFIG_VIOLATES_RISK_POLICY", 422)
    plan["broker"] = broker
    return plan


def validate_user_config(raw: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise AppError("Configuration must be an object.", "CONFIG_INVALID", 422)
    clean = copy.deepcopy(DEFAULT_USER_CONFIG)
    for key, value in raw.items():
        if key in clean:
            clean[key] = value
    clean["market"] = "india"
    clean["currency"] = "INR"
    if clean.get("trading_style") not in SUPPORTED_STYLES:
        raise AppError("trading_style must be one of: %s." % ", ".join(SUPPORTED_STYLES),
                       "CONFIG_INVALID", 422)
    for key in ("allow_leverage", "allow_fno", "allow_short", "allow_options", "allow_margin",
                "forced_trades"):
        if clean.get(key) is not False:
            raise AppError("%s must be false: the Version 3 policy forbids it." % key,
                           "CONFIG_VIOLATES_RISK_POLICY", 422)
    if not isinstance(clean.get("simulation_mode"), bool):
        raise AppError("simulation_mode must be true or false.", "CONFIG_INVALID", 422)

    _num(clean, "max_capital_inr", 4000.0, MAX_CAPITAL_INR)
    _int(clean, "max_slots", 1, MAX_SLOTS)
    _num(clean, "max_per_slot_inr", 25.0, MAX_PER_SLOT_INR)
    _int(clean, "max_trades_per_day", 1, 20)
    _int(clean, "max_orders_per_day", 1, 40)
    if clean["max_orders_per_day"] < clean["max_trades_per_day"]:
        raise AppError("max_orders_per_day must be at least max_trades_per_day.",
                       "CONFIG_INVALID", 422)
    _num(clean, "stop_loss_pct", 0.5, STOP_LOSS_PCT)
    _num(clean, "take_profit_pct", 0.5, 25.0)
    _num(clean, "daily_loss_limit_inr", 1.0, DAILY_LOSS_LIMIT_INR)
    _num(clean, "max_drawdown_pct", 1.0, 20.0)
    _num(clean, "max_exposure_inr", 500.0, MAX_CAPITAL_INR)
    _int(clean, "max_holding_minutes", 1, 390)
    _num(clean, "min_reward_risk", 1.0, 5.0)
    if clean["max_exposure_inr"] > clean["max_capital_inr"]:
        raise AppError("max_exposure_inr cannot be above max_capital_inr.", "CONFIG_INVALID", 422)
    if clean["max_per_slot_inr"] * clean["max_slots"] < clean["max_per_slot_inr"]:
        raise AppError("Slot configuration is invalid.", "CONFIG_INVALID", 422)

    from trader_core.markets import parse_hhmm
    for key in ("trading_start", "trading_end", "no_new_entries_after"):
        try:
            parse_hhmm(clean.get(key))
        except ValueError as exc:
            raise AppError("%s: %s" % (key, exc), "CONFIG_INVALID", 422)
    start = _minutes(clean["trading_start"])
    end = _minutes(clean["trading_end"])
    cutoff = _minutes(clean["no_new_entries_after"])
    if start < _minutes("09:15"):
        raise AppError("trading_start cannot be before the NSE open at 09:15.", "CONFIG_INVALID", 422)
    if end > _minutes("15:30"):
        raise AppError("trading_end cannot be after the NSE close at 15:30.", "CONFIG_INVALID", 422)
    if end <= start:
        raise AppError("trading_end must be after trading_start.", "CONFIG_INVALID", 422)
    if cutoff < start or cutoff >= end:
        raise AppError("no_new_entries_after must be between trading_start and trading_end.",
                       "CONFIG_INVALID", 422)

    kill_switch = round(float(clean["max_capital_inr"]) * (1.0 - float(clean["max_drawdown_pct"]) / 100.0), 2)
    if kill_switch < KILL_SWITCH_EQUITY_INR - 1e-9:
        raise AppError(
            "The drawdown setting puts the kill switch at %.2f INR, below the Version 3 floor of %.0f INR."
            % (kill_switch, KILL_SWITCH_EQUITY_INR),
            "CONFIG_VIOLATES_RISK_POLICY", 422,
        )
    clean["kill_switch_equity_inr"] = kill_switch
    build_plan(clean)  # validates the full V3 plan
    return clean


def config_with_derived(config: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(config)
    out["kill_switch_equity_inr"] = round(
        float(config.get("max_capital_inr", MAX_CAPITAL_INR)) *
        (1.0 - float(config.get("max_drawdown_pct", 20.0)) / 100.0), 2)
    return out


def preference_config(pref: TradingPreference) -> Dict[str, Any]:
    merged = copy.deepcopy(DEFAULT_USER_CONFIG)
    if isinstance(pref.config_json, dict):
        merged.update(pref.config_json)
    return config_with_derived(merged)


def record_risk_event(db: Session, user_id: int, event_type: str, symbol: Optional[str],
                      allowed: bool, reasons: List[str], details: Optional[Dict[str, Any]] = None) -> RiskEvent:
    row = RiskEvent(user_id=user_id, event_type=event_type, symbol=symbol, allowed=allowed,
                    reasons=list(reasons), details_json=details or {})
    db.add(row)
    return row


def validate_new_entry(db: Session, user_id: int, config: Dict[str, Any], state: Dict[str, Any],
                       symbol: str, qty: int, price: float, stop_price: float,
                       target_price: float, *, now: Optional[Any] = None,
                       data_fresh: bool = True, market_open: bool = True,
                       emergency_stop: bool = False, orders_today: int = 0,
                       trades_today: int = 0) -> Dict[str, Any]:
    """Full backend check for a long entry. Returns allowed, reasons and details."""
    symbol = str(symbol or "").upper()
    reasons: List[str] = []
    checks: Dict[str, Any] = {}
    if emergency_stop:
        reasons.append("EMERGENCY_STOP")
    if not data_fresh:
        reasons.append("DATA_STALE")
    if not market_open:
        reasons.append("MARKET_CLOSED")
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        reasons.append("INVALID_QUANTITY")
    if not _is_num(price) or float(price) <= 0:
        reasons.append("INVALID_PRICE")
    if not _is_num(stop_price) or float(stop_price) <= 0 or float(stop_price) >= float(price):
        reasons.append("INVALID_STOP")
    if not _is_num(target_price) or float(target_price) <= float(price):
        reasons.append("INVALID_TARGET")
    if "INVALID_QUANTITY" in reasons or "INVALID_PRICE" in reasons or "INVALID_STOP" in reasons \
            or "INVALID_TARGET" in reasons:
        checks["input_valid"] = False
    else:
        checks["input_valid"] = True
        risk_per_share = float(price) - float(stop_price)
        rr = (float(target_price) - float(price)) / risk_per_share
        checks["reward_risk"] = round(rr, 3)
        if rr < float(config["min_reward_risk"]) - 1e-9:
            reasons.append("REWARD_RISK_TOO_LOW")
        stop_pct = 100.0 * risk_per_share / float(price)
        checks["stop_pct"] = round(stop_pct, 3)
        if stop_pct > float(config["stop_loss_pct"]) + 1e-9:
            reasons.append("STOP_WIDER_THAN_POLICY")

    try:
        plan = build_plan(config)
    except AppError:
        plan = None
        reasons.append("CONFIG_INVALID")
    if plan is not None and "INVALID_QUANTITY" not in reasons and "INVALID_PRICE" not in reasons:
        guard = PortfolioGuard(state["starting_equity_inr"], state["day"], plan)
        guard.realized_net = float(state["realized_net_today_inr"])
        for sym, pos in state["open_positions_map"].items():
            guard.open_positions[sym] = {"qty": pos["qty"], "entry_price": pos["avg_entry_price"]}
            guard.marks[sym] = pos.get("current_price") or pos["avg_entry_price"]
        gcheck = guard.check_entry(symbol)
        if not gcheck["allowed"]:
            reasons.extend(gcheck["reasons"])
        checks["equity_inr"] = gcheck["equity_inr"]
        checks["slots_used"] = gcheck["slots_used"]
        checks["max_slots"] = gcheck["max_slots"]

        # Slot size including estimated entry and exit costs.
        alloc = allocate_slot(symbol, float(price) if _is_num(price) and price > 0 else 1.0,
                              state["equity_inr"], state["available_cash_inr"],
                              list(state["open_positions_map"].keys()), plan)
        slot = alloc.get("slot") or {}
        checks["slot_outlay_inr"] = slot.get("total_outlay_inr")
        checks["slot_cap_inr"] = float(plan["max_per_slot_inr"])
        checks["estimated_charges_inr"] = round(
            float(slot.get("buy_charges_inr", 0.0)) + float(slot.get("reserved_sell_charges_inr", 0.0)), 2)
        if not alloc.get("allowed"):
            reasons.extend([r for r in alloc.get("reasons", []) if r not in reasons])
            if "MAX_SLOTS" in alloc.get("reasons", []) and "MAX_SLOTS" not in reasons:
                reasons.append("MAX_SLOTS")
        if qty > int(slot.get("qty", 0)):
            reasons.append("QUANTITY_EXCEEDS_SLOT_CAP")
        if "INVALID_PRICE" not in reasons and _is_num(price):
            buy = charges_core.side_charges("buy", qty * float(price), "MIS")
            sell = charges_core.side_charges("sell", qty * float(stop_price), "MIS")
            outlay = qty * float(price) + buy["total_inr"] + sell["total_inr"]
            checks["order_outlay_inr"] = round(outlay, 2)
            checks["estimated_charges_inr"] = round(buy["total_inr"] + sell["total_inr"], 2)
            if outlay > float(plan["max_per_slot_inr"]) + 1e-9:
                if "QUANTITY_EXCEEDS_SLOT_CAP" not in reasons:
                    reasons.append("SLOT_CAP_EXCEEDED")
            if qty * float(price) + buy["total_inr"] > float(state["available_cash_inr"]) + 1e-6:
                reasons.append("INSUFFICIENT_CASH")
            if qty * float(price) > float(config["max_exposure_inr"]) + 1e-6:
                reasons.append("MAX_EXPOSURE_EXCEEDED")
        if orders_today >= int(config["max_orders_per_day"]):
            reasons.append("MAX_ORDERS_PER_DAY")
        if trades_today >= int(config["max_trades_per_day"]):
            reasons.append("MAX_TRADES_PER_DAY")

    # De-duplicate while preserving order.
    reasons = list(dict.fromkeys(reasons))
    allowed = not reasons
    if allowed:
        # Duplicate checks live in the database.
        active = db.scalar(select(func.count(Order.id)).where(
            Order.user_id == user_id, Order.symbol == symbol, Order.side == "BUY",
            Order.status.in_(("pending", "submitted", "partial")),
        ))
        if active:
            reasons.append("DUPLICATE_ACTIVE_ORDER")
        open_pos = db.scalar(select(Position).where(
            Position.user_id == user_id, Position.symbol == symbol, Position.status == "open"))
        if open_pos is not None:
            reasons.append("DUPLICATE_POSITION")
        pending_prop = db.scalar(select(func.count(OrderProposal.id)).where(
            OrderProposal.user_id == user_id, OrderProposal.symbol == symbol, OrderProposal.side == "BUY",
            OrderProposal.status == "proposed",
        ))
        if pending_prop:
            reasons.append("DUPLICATE_PROPOSAL")
        reasons = list(dict.fromkeys(reasons))
        allowed = not reasons
    result = {"allowed": allowed, "reasons": reasons, "checks": checks, "symbol": symbol,
              "qty": qty, "price": price, "stop_price": stop_price, "target_price": target_price,
              "forced": False}
    record_risk_event(db, user_id, "entry_check", symbol, allowed, reasons, checks)
    return result


def validate_exit(db: Session, user_id: int, state: Dict[str, Any], symbol: str, qty: int,
                  *, emergency_stop: bool = False) -> Dict[str, Any]:
    symbol = str(symbol or "").upper()
    reasons: List[str] = []
    if emergency_stop:
        reasons.append("EMERGENCY_STOP")
    pos = state["open_positions_map"].get(symbol)
    if pos is None:
        reasons.append("NO_OPEN_POSITION")
    elif not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0 or qty > int(pos["qty"]):
        reasons.append("INVALID_EXIT_QUANTITY")
    allowed = not reasons
    result = {"allowed": allowed, "reasons": reasons, "symbol": symbol, "qty": qty, "side": "SELL"}
    record_risk_event(db, user_id, "exit_check", symbol, allowed, reasons, {"qty": qty})
    return result


__all__ = [
    "DEFAULT_USER_CONFIG", "HARD_LIMITS", "SUPPORTED_MODES", "SUPPORTED_STYLES",
    "validate_user_config", "build_plan", "config_with_derived", "preference_config",
    "record_risk_event", "validate_new_entry", "validate_exit",
]
