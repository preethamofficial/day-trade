"""Version 3 India trading plan: bounds, guards, authorization, reconciliation.

The plan runs NSE cash equity intraday trading through Groww inside hard
limits:
  - maximum capital INR 5,000
  - at most 10 slots
  - at most INR 500 per slot, including brokerage and taxes
  - a 20 percent per-position stop-loss
  - a INR 1,000 daily portfolio loss limit
  - a kill switch that blocks new entries when equity drops below INR 4,000
  - no leverage, no F&O, no short selling, no forced trades

This module does not send orders. It validates the plan, sizes slots so that
costs fit the cap, tracks the guard state, records explicit session
authorization, reconciles planned orders against ACTUAL Groww orders and
trades, and builds the daily net P&L report. A fill is never assumed: only
broker trade rows count as executed quantity.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

from . import charges as charges_mod
from .markets import get_profile, parse_hhmm
from .workspace import atomic_write_json, build_envelope, utc_now

PLAN_VERSION = "3.0"
CURRENCY = "INR"

MAX_CAPITAL_INR = 5000.0
MAX_SLOTS = 10
MAX_PER_SLOT_INR = 500.0
STOP_LOSS_PCT = 20.0
DAILY_LOSS_LIMIT_INR = 1000.0
KILL_SWITCH_EQUITY_INR = 4000.0
EXCHANGE = "NSE"
SEGMENT = "CASH"
PRODUCT = "MIS"

FORBIDDEN_TRUE_KEYS = (
    "allow_leverage", "allow_fno", "allow_short", "allow_options",
    "allow_margin", "forced_trades",
)

PLAN_NOTE = (
    "Version 3 India plan example, not a recommendation and not financial advice. "
    "Hard limits: INR 5,000 max capital, 10 slots, INR 500 per slot including "
    "brokerage and taxes, 20 percent per-position stop-loss, INR 1,000 daily "
    "portfolio loss limit, kill switch below INR 4,000 equity. NSE cash equities "
    "only through Groww. No leverage, no F&O, no short selling, no forced trades. "
    "Real-money automation needs explicit session authorization. Live order "
    "placement stays disabled until the compliance review passes."
)


class IndiaV3Error(Exception):
    pass


def default_plan() -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "plan_version": PLAN_VERSION,
        "market": "india",
        "currency": CURRENCY,
        "broker": "groww",
        "paper": True,
        "exchange": EXCHANGE,
        "segment": SEGMENT,
        "product": PRODUCT,
        "max_capital_inr": MAX_CAPITAL_INR,
        "max_slots": MAX_SLOTS,
        "max_per_slot_inr": MAX_PER_SLOT_INR,
        "stop_loss_pct": STOP_LOSS_PCT,
        "daily_loss_limit_inr": DAILY_LOSS_LIMIT_INR,
        "kill_switch_equity_inr": KILL_SWITCH_EQUITY_INR,
        "include_charges_in_allocation": True,
        "require_session_authorization": True,
        "require_execution_reconciliation": True,
        "automation": "bounded",
        "allow_leverage": False,
        "allow_fno": False,
        "allow_short": False,
        "allow_options": False,
        "allow_margin": False,
        "forced_trades": False,
        "entry_start": "09:30",
        "no_entries_after": "14:30",
        "flat_by": "15:15",
        "symbols": [],
        "note": PLAN_NOTE,
    }


def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def validate_plan(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Validate a plan against the Version 3 limits. Returns (clean, warnings)."""
    if not isinstance(raw, dict):
        raise IndiaV3Error("plan must be a JSON object")
    plan = default_plan()
    plan.update(raw)
    warnings: List[str] = []

    if str(plan.get("plan_version")) != PLAN_VERSION:
        raise IndiaV3Error("plan_version must be %s" % PLAN_VERSION)
    if plan.get("market") != "india":
        raise IndiaV3Error("market must be india")
    if plan.get("currency") != CURRENCY:
        raise IndiaV3Error("currency must be INR")
    if str(plan.get("broker")).lower() != "groww":
        raise IndiaV3Error("broker must be groww")
    if plan.get("exchange") != EXCHANGE:
        raise IndiaV3Error("exchange must be NSE for the Version 3 plan")
    if plan.get("segment") != SEGMENT:
        raise IndiaV3Error("segment must be CASH: no F&O")
    if plan.get("product") != PRODUCT:
        raise IndiaV3Error("product must be MIS (intraday cash equity)")

    for key in FORBIDDEN_TRUE_KEYS:
        if plan.get(key) is not False:
            raise IndiaV3Error("%s must be false in the Version 3 plan" % key)

    checks = (
        ("max_capital_inr", MAX_CAPITAL_INR, "capital"),
        ("max_per_slot_inr", MAX_PER_SLOT_INR, "per-slot cap"),
        ("daily_loss_limit_inr", DAILY_LOSS_LIMIT_INR, "daily loss limit"),
    )
    for key, limit, label in checks:
        val = plan.get(key)
        if not _is_num(val) or float(val) <= 0:
            raise IndiaV3Error("%s must be a positive number" % key)
        if float(val) > limit:
            raise IndiaV3Error("%s %s exceeds the Version 3 limit %.2f" % (label, val, limit))
        plan[key] = float(val)
    ks = plan.get("kill_switch_equity_inr")
    if not _is_num(ks) or float(ks) <= 0:
        raise IndiaV3Error("kill_switch_equity_inr must be a positive number")
    if float(ks) < KILL_SWITCH_EQUITY_INR:
        raise IndiaV3Error(
            "kill switch equity %.2f is below the Version 3 floor %.2f"
            % (float(ks), KILL_SWITCH_EQUITY_INR))
    if float(ks) > MAX_CAPITAL_INR:
        raise IndiaV3Error("kill switch equity cannot be above the capital cap %.2f" % MAX_CAPITAL_INR)
    plan["kill_switch_equity_inr"] = float(ks)

    rng = "number of slots"
    if not isinstance(plan.get("max_slots"), int) or isinstance(plan.get("max_slots"), bool):
        raise IndiaV3Error("%s must be a whole number" % rng)
    if not 1 <= plan["max_slots"] <= MAX_SLOTS:
        raise IndiaV3Error("%s must be 1 to %d" % (rng, MAX_SLOTS))

    sl = plan.get("stop_loss_pct")
    if not _is_num(sl) or float(sl) <= 0 or float(sl) > STOP_LOSS_PCT:
        raise IndiaV3Error("stop_loss_pct must be above 0 and at most %.1f" % STOP_LOSS_PCT)
    plan["stop_loss_pct"] = float(sl)

    if plan.get("include_charges_in_allocation") is not True:
        raise IndiaV3Error("include_charges_in_allocation must be true")
    if plan.get("require_session_authorization") is not True:
        raise IndiaV3Error("require_session_authorization must be true")
    if plan.get("require_execution_reconciliation") is not True:
        raise IndiaV3Error("require_execution_reconciliation must be true")
    if str(plan.get("automation", "")).lower() not in ("bounded", "manual", "off"):
        raise IndiaV3Error("automation must be bounded, manual or off")
    if plan.get("automation") == "bounded" and plan.get("paper") is not True:
        warnings.append(
            "paper is false: real-money automation still needs explicit session authorization "
            "and live order placement stays disabled until the compliance review passes"
        )
    for key in ("entry_start", "no_entries_after", "flat_by"):
        try:
            parse_hhmm(plan.get(key))
        except ValueError as exc:
            raise IndiaV3Error("%s: %s" % (key, exc))
    if not isinstance(plan.get("symbols"), list):
        raise IndiaV3Error("symbols must be a list")
    plan["symbols"] = [str(s).strip().upper() for s in plan["symbols"] if str(s).strip()]
    return plan, warnings


def load_plan(path: Optional[str] = None) -> Tuple[Dict[str, Any], List[str]]:
    if path is None:
        return validate_plan(default_plan())
    if not os.path.exists(path):
        raise IndiaV3Error("plan file not found: %s" % path)
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise IndiaV3Error("cannot read plan %s: %s" % (path, exc))
    if isinstance(raw, dict) and "payload" in raw:
        raw = raw["payload"]
    return validate_plan(raw)


# ------------------------------------------------------------------ allocation


def allocate_slot(
    symbol: str,
    price: float,
    equity: float,
    available_cash: float,
    open_symbols: Optional[List[str]] = None,
    plan: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Size one slot so that buy cost plus charges stays inside the slot cap.

    The estimate reserves the buy charges and the sell charges at the planned
    stop, so brokerage and taxes are paid out of the INR 500 slot cap and not
    from the rest of the account.
    """
    cfg, _ = validate_plan(plan or {})
    symbol = str(symbol or "").strip().upper()
    price = float(price)
    if not symbol:
        raise IndiaV3Error("symbol is required")
    if price <= 0:
        raise IndiaV3Error("price must be positive")
    open_symbols = [str(s).upper() for s in (open_symbols or [])]
    rejected: List[str] = []

    if float(equity) < cfg["kill_switch_equity_inr"]:
        rejected.append("KILL_SWITCH_EQUITY")
    if symbol in open_symbols:
        rejected.append("DUPLICATE_POSITION")
    if len(open_symbols) >= cfg["max_slots"]:
        rejected.append("MAX_SLOTS")

    stop_price = round(price * (1.0 - cfg["stop_loss_pct"] / 100.0), 2)
    cash_cap = min(float(available_cash), float(cfg["max_capital_inr"]), float(cfg["max_per_slot_inr"]))
    slot_cap = float(cfg["max_per_slot_inr"])
    lot = 1
    qty = int(max(0.0, cash_cap) // price) if price > 0 else 0
    allocation: Dict[str, Any] = {}
    while qty > 0:
        buy_value = qty * price
        buy = charges_mod.side_charges("buy", buy_value, cfg["product"])
        sell = charges_mod.side_charges("sell", qty * stop_price, cfg["product"])
        total_outlay = buy_value + buy["total_inr"] + sell["total_inr"]
        if total_outlay <= cash_cap + 1e-9 and total_outlay <= slot_cap + 1e-9:
            allocation = {
                "qty": qty,
                "price": round(price, 4),
                "buy_value_inr": round(buy_value, 2),
                "buy_charges_inr": buy["total_inr"],
                "reserved_sell_charges_inr": sell["total_inr"],
                "total_outlay_inr": round(total_outlay, 2),
                "slot_cap_inr": slot_cap,
                "cap_used_pct": round(100.0 * total_outlay / slot_cap, 2) if slot_cap else 0.0,
                "stop_price": stop_price,
                "stop_loss_pct": cfg["stop_loss_pct"],
                "stop_distance_inr": round(price - stop_price, 2),
                "planned_max_loss_inr": round(
                    (price - stop_price) * qty + buy["total_inr"] + sell["total_inr"], 2),
                "worst_case_loss_pct_of_capital": round(
                    100.0 * ((price - stop_price) * qty + buy["total_inr"] + sell["total_inr"])
                    / cfg["max_capital_inr"], 2),
                "charges_breakdown": {"buy": buy, "sell_at_stop": sell},
            }
            break
        qty -= lot

    allowed = not rejected and qty > 0
    if qty <= 0 and not rejected:
        rejected.append("SLOT_CAP_TOO_SMALL")
    out: Dict[str, Any] = {
        "plan_version": PLAN_VERSION,
        "market": "india",
        "currency": CURRENCY,
        "broker": "groww",
        "exchange": cfg["exchange"],
        "segment": cfg["segment"],
        "product": cfg["product"],
        "symbol": symbol,
        "allowed": allowed,
        "forced": False,
        "status": "ALLOCATED" if allowed else "BLOCKED",
        "reasons": rejected,
        "equity_inr": round(float(equity), 2),
        "available_cash_inr": round(float(available_cash), 2),
        "slots_used": len(open_symbols),
        "max_slots": cfg["max_slots"],
        "slot": allocation,
        "note": "Plan only. No order was sent. Brokerage and taxes are included in the slot cap.",
    }
    return out


# ------------------------------------------------------------------ guard


class PortfolioGuard:
    """Day-level portfolio limits for the Version 3 plan."""

    def __init__(self, starting_equity: float, day: Optional[str] = None,
                 plan: Optional[Dict[str, Any]] = None):
        cfg, _ = validate_plan(plan or {})
        if starting_equity <= 0:
            raise IndiaV3Error("starting_equity must be positive")
        self.plan = cfg
        self.day = day or datetime.date.today().isoformat()
        self.starting_equity = float(starting_equity)
        self.realized_net = 0.0
        self.open_positions: Dict[str, Dict[str, float]] = {}
        self.marks: Dict[str, float] = {}
        self.trades = 0
        self.blocks: List[Dict[str, Any]] = []

    @property
    def kill_switch_equity(self) -> float:
        return float(self.plan["kill_switch_equity_inr"])

    @property
    def daily_loss_limit(self) -> float:
        return float(self.plan["daily_loss_limit_inr"])

    def unrealized(self) -> float:
        total = 0.0
        for sym, pos in self.open_positions.items():
            px = float(self.marks.get(sym, pos["entry_price"]))
            total += (px - float(pos["entry_price"])) * float(pos["qty"])
        return round(total, 4)

    def equity(self) -> float:
        return round(self.starting_equity + self.realized_net + self.unrealized(), 4)

    def net_pnl(self) -> float:
        return round(self.realized_net + self.unrealized(), 4)

    def kill_switch_active(self) -> bool:
        return self.equity() < self.kill_switch_equity - 1e-9

    def daily_loss_breached(self) -> bool:
        return self.net_pnl() <= -self.daily_loss_limit + 1e-9

    def open_slot(self, symbol: str, qty: int, entry_price: float) -> Dict[str, Any]:
        symbol = str(symbol).upper()
        if symbol in self.open_positions:
            raise IndiaV3Error("position already open for %s" % symbol)
        if len(self.open_positions) >= int(self.plan["max_slots"]):
            raise IndiaV3Error("all %d slots are in use" % int(self.plan["max_slots"]))
        value = float(qty) * float(entry_price)
        if value > float(self.plan["max_per_slot_inr"]) + 1e-9:
            raise IndiaV3Error("slot value %.2f exceeds the per-slot cap %.2f"
                               % (value, float(self.plan["max_per_slot_inr"])))
        self.open_positions[symbol] = {"qty": int(qty), "entry_price": float(entry_price)}
        return dict(self.open_positions[symbol])

    def mark(self, symbol: str, price: float) -> None:
        self.marks[str(symbol).upper()] = float(price)

    def close_slot(self, symbol: str, exit_price: float) -> Dict[str, Any]:
        symbol = str(symbol).upper()
        pos = self.open_positions.pop(symbol, None)
        if pos is None:
            raise IndiaV3Error("no open position for %s" % symbol)
        gross = (float(exit_price) - float(pos["entry_price"])) * float(pos["qty"])
        self.realized_net = round(self.realized_net + gross, 4)
        self.trades += 1
        return {"symbol": symbol, "qty": int(pos["qty"]), "entry_price": pos["entry_price"],
                "exit_price": float(exit_price), "gross_pnl": round(gross, 4)}

    def record_realized_net(self, net_pnl: float) -> None:
        """Record a reconciled closed trade net of brokerage and taxes."""
        self.realized_net = round(self.realized_net + float(net_pnl), 4)
        self.trades += 1

    def check_entry(self, symbol: str) -> Dict[str, Any]:
        symbol = str(symbol).upper()
        reasons: List[str] = []
        if self.kill_switch_active():
            reasons.append("KILL_SWITCH_EQUITY")
        if self.daily_loss_breached():
            reasons.append("DAILY_LOSS_LIMIT")
        if symbol in self.open_positions:
            reasons.append("DUPLICATE_POSITION")
        if len(self.open_positions) >= int(self.plan["max_slots"]):
            reasons.append("MAX_SLOTS")
        allowed = not reasons
        if not allowed:
            self.blocks.append({"symbol": symbol, "reasons": reasons})
        return {
            "symbol": symbol, "allowed": allowed, "reasons": reasons,
            "forced": False, "kill_switch_active": self.kill_switch_active(),
            "daily_loss_breached": self.daily_loss_breached(),
            "equity_inr": self.equity(), "slots_used": len(self.open_positions),
            "max_slots": int(self.plan["max_slots"]),
            "note": "New entries are blocked. Open positions keep their own stops.",
        }

    def snapshot(self) -> Dict[str, Any]:
        return {
            "day": self.day,
            "plan_version": PLAN_VERSION,
            "starting_equity_inr": round(self.starting_equity, 2),
            "equity_inr": self.equity(),
            "realized_net_inr": round(self.realized_net, 2),
            "unrealized_inr": round(self.unrealized(), 2),
            "net_pnl_inr": self.net_pnl(),
            "daily_loss_limit_inr": self.daily_loss_limit,
            "daily_loss_used_inr": round(max(0.0, -min(self.net_pnl(), 0.0)), 2),
            "daily_loss_breached": self.daily_loss_breached(),
            "kill_switch_equity_inr": self.kill_switch_equity,
            "kill_switch_active": self.kill_switch_active(),
            "slots_used": len(self.open_positions),
            "max_slots": int(self.plan["max_slots"]),
            "open_positions": {k: dict(v) for k, v in self.open_positions.items()},
            "closed_trades": self.trades,
            "new_entries_allowed": not (self.kill_switch_active() or self.daily_loss_breached()),
            "forced": False,
        }


# ------------------------------------------------------------------ authorization


class SessionAuthorization:
    """One explicit authorization for one session. It never auto-renews."""

    def __init__(self, session_date: str, authorized_by: str, max_capital_inr: float,
                 max_loss_inr: float, symbols: Optional[List[str]] = None,
                 authorization_text: str = "yes", authorized_at: Optional[str] = None,
                 live_execution_enabled: bool = False):
        datetime.date.fromisoformat(session_date)
        if not str(authorized_by or "").strip():
            raise IndiaV3Error("authorized_by is required for session authorization")
        if str(authorization_text or "").strip().lower() != "yes":
            raise IndiaV3Error("explicit session authorization needs the user to type yes")
        if not _is_num(max_capital_inr) or float(max_capital_inr) <= 0 \
                or float(max_capital_inr) > MAX_CAPITAL_INR:
            raise IndiaV3Error("authorized capital must be above 0 and at most %.0f INR" % MAX_CAPITAL_INR)
        if not _is_num(max_loss_inr) or float(max_loss_inr) < 0 \
                or float(max_loss_inr) > DAILY_LOSS_LIMIT_INR:
            raise IndiaV3Error("authorized max loss must be 0 to %.0f INR" % DAILY_LOSS_LIMIT_INR)
        self.session_date = session_date
        self.authorized_by = str(authorized_by).strip()
        self.max_capital_inr = float(max_capital_inr)
        self.max_loss_inr = float(max_loss_inr)
        self.symbols = [str(s).strip().upper() for s in (symbols or []) if str(s).strip()]
        self.authorized_at = authorized_at or utc_now().isoformat().replace("+00:00", "Z")
        # Live execution is disabled by design until the compliance review passes.
        self.live_execution_enabled = False

    def is_valid_for(self, day: str) -> bool:
        """Valid only for the exact session date it names."""
        return str(day) == self.session_date

    def record(self) -> Dict[str, Any]:
        return {
            "plan_version": PLAN_VERSION,
            "session_date": self.session_date,
            "authorized_by": self.authorized_by,
            "authorized_at": self.authorized_at,
            "explicit_yes": True,
            "max_capital_inr": self.max_capital_inr,
            "max_loss_inr": self.max_loss_inr,
            "symbols": list(self.symbols),
            "single_session_only": True,
            "live_execution_enabled": False,
            "broker": "groww",
            "exchange": EXCHANGE,
            "segment": SEGMENT,
            "note": (
                "One session only. This records the user's explicit limit for the named "
                "date. It does not enable live orders; live execution stays disabled until "
                "the compliance review passes."
            ),
        }


def authorize_session(day: str, user_typed: str, authorized_by: str,
                      max_capital_inr: float = MAX_CAPITAL_INR,
                      max_loss_inr: float = DAILY_LOSS_LIMIT_INR,
                      symbols: Optional[List[str]] = None) -> SessionAuthorization:
    return SessionAuthorization(day, authorized_by, max_capital_inr, max_loss_inr,
                                symbols, authorization_text=user_typed)


# ------------------------------------------------------------------ reconciliation


def _first(d: Dict[str, Any], keys: Tuple[str, ...], default: Any = None) -> Any:
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def _num_or_none(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v


def reconcile_executions(planned_orders: List[Dict[str, Any]],
                         groww_orders: List[Dict[str, Any]],
                         groww_trades: List[Dict[str, Any]],
                         product: str = PRODUCT) -> Dict[str, Any]:
    """Match planned orders with ACTUAL Groww orders and trade rows.

    Executed quantity and price come only from broker trade rows. A broker
    order that says EXECUTED without trade rows is UNVERIFIED and counts as
    zero filled quantity. Unmatched broker orders and trades are reported.
    """
    if not isinstance(planned_orders, list):
        raise IndiaV3Error("planned_orders must be a list")
    if not isinstance(groww_orders, list) or not isinstance(groww_trades, list):
        raise IndiaV3Error("groww_orders and groww_trades must be lists")

    trades_by_order: Dict[str, List[Dict[str, Any]]] = {}
    for tr in groww_trades:
        oid = _first(tr, ("groww_order_id", "growwOrderId", "order_id", "orderId"))
        if oid is None:
            continue
        trades_by_order.setdefault(str(oid), []).append(tr)

    orders_by_ref: Dict[str, Dict[str, Any]] = {}
    orders_by_id: Dict[str, Dict[str, Any]] = {}
    for o in groww_orders:
        oid = _first(o, ("groww_order_id", "growwOrderId", "order_id", "orderId"))
        ref = _first(o, ("order_reference_id", "orderReferenceId", "reference_id"))
        if oid is not None:
            orders_by_id[str(oid)] = o
        if ref is not None:
            orders_by_ref[str(ref)] = o

    items: List[Dict[str, Any]] = []
    matched_order_ids = set()
    matched_refs = set()
    totals = {"buy_value_inr": 0.0, "sell_value_inr": 0.0, "buy_charges_inr": 0.0,
              "sell_charges_inr": 0.0, "charges_inr": 0.0}

    for plan in planned_orders:
        ref = _first(plan, ("order_reference_id", "reference_id", "ref"))
        plan_sym = str(_first(plan, ("symbol", "trading_symbol"), "") or "").upper()
        plan_side = str(_first(plan, ("side", "transaction_type"), "") or "").upper()
        plan_qty = int(plan.get("qty", plan.get("quantity", 0)) or 0)
        broker_order = orders_by_ref.get(str(ref)) if ref is not None else None
        if broker_order is None:
            # Fall back to symbol+side+unfilled matching only when the plan has no reference.
            if ref is None:
                for o in groww_orders:
                    oid = str(_first(o, ("groww_order_id", "growwOrderId", "order_id", "orderId"), ""))
                    if oid in matched_order_ids:
                        continue
                    oside = str(_first(o, ("transaction_type", "transactionType", "side"), "") or "").upper()
                    osym = str(_first(o, ("trading_symbol", "tradingSymbol", "symbol"), "") or "").upper()
                    if oside == plan_side and osym == plan_sym:
                        broker_order = o
                        break
        if broker_order is None:
            items.append({
                "order_reference_id": ref, "symbol": plan_sym, "side": plan_side,
                "planned_qty": plan_qty, "broker_order_id": None,
                "broker_status": None, "filled_qty": 0, "avg_fill_price": None,
                "status": "NOT_FOUND",
                "reason": "no matching Groww order; treated as not executed (no fill assumed)",
                "assumed_fill": False,
            })
            continue
        oid = _first(broker_order, ("groww_order_id", "growwOrderId", "order_id", "orderId"))
        oid_s = str(oid) if oid is not None else ""
        matched_order_ids.add(oid_s)
        bref = _first(broker_order, ("order_reference_id", "orderReferenceId", "reference_id"))
        if bref is not None:
            matched_refs.add(str(bref))
        bstatus = str(_first(broker_order, ("order_status", "orderStatus", "status"), "") or "").upper()
        bside = str(_first(broker_order, ("transaction_type", "transactionType", "side"), "") or "").upper()
        bsym = str(_first(broker_order, ("trading_symbol", "tradingSymbol", "symbol"), "") or "").upper()
        side = bside or plan_side
        symbol = bsym or plan_sym
        trades = trades_by_order.get(oid_s, []) if oid_s else []
        qty_sum = 0
        notional = 0.0
        fill_prices = []
        for tr in trades:
            tq = _first(tr, ("quantity", "qty", "filled_quantity", "filledQuantity"))
            tp = _first(tr, ("price", "trade_price", "tradePrice", "average_price", "avg_price"))
            tq_n, tp_n = _num_or_none(tq), _num_or_none(tp)
            if tq_n is None or tp_n is None or tq_n <= 0:
                continue
            qty_sum += int(tq_n)
            notional += tq_n * tp_n
            fill_prices.append(tp_n)
        filled_qty = qty_sum
        avg_price = round(notional / qty_sum, 4) if qty_sum > 0 else None
        if filled_qty == 0:
            if bstatus in ("EXECUTED", "COMPLETE", "COMPLETED", "FILLED"):
                status = "UNVERIFIED"
                reason = "broker order reports a fill but no trade rows exist; no fill is assumed"
            elif bstatus in ("REJECTED", "CANCELLED", "CANCELLED_BY_USER", "FAILED"):
                status = "REJECTED" if "REJECT" in bstatus else "CANCELLED"
                reason = "broker order status is %s; no fill" % bstatus
            else:
                status = "PENDING"
                reason = "no broker trade rows yet; no fill is assumed"
        else:
            if plan_qty and filled_qty == plan_qty:
                status = "RECONCILED"
                reason = "broker trade rows match the planned quantity"
            elif plan_qty and filled_qty < plan_qty:
                status = "PARTIAL"
                reason = "broker trade rows show a partial fill (%d of %d)" % (filled_qty, plan_qty)
            elif plan_qty and filled_qty > plan_qty:
                status = "OVERFILL"
                reason = "broker trade rows exceed the planned quantity (%d of %d)" % (filled_qty, plan_qty)
            else:
                status = "RECONCILED"
                reason = "broker trade rows found"
        item: Dict[str, Any] = {
            "order_reference_id": ref if ref is not None else bref,
            "symbol": symbol, "side": side, "planned_qty": plan_qty,
            "broker_order_id": oid_s or None, "broker_status": bstatus or None,
            "trade_rows": len(trades), "filled_qty": filled_qty,
            "avg_fill_price": avg_price, "status": status, "reason": reason,
            "assumed_fill": False,
        }
        if filled_qty > 0 and avg_price is not None:
            value = round(filled_qty * avg_price, 4)
            ch = charges_mod.side_charges(side.lower(), value, product)
            item["value_inr"] = round(value, 2)
            item["charges_inr"] = ch["total_inr"]
            item["charges"] = ch
            item["net_cash_flow_inr"] = round(
                -value - ch["total_inr"] if side.upper() == "BUY" else value - ch["total_inr"], 2)
            if side.upper() == "BUY":
                totals["buy_value_inr"] += value
                totals["buy_charges_inr"] += ch["total_inr"]
            else:
                totals["sell_value_inr"] += value
                totals["sell_charges_inr"] += ch["total_inr"]
            totals["charges_inr"] += ch["total_inr"]
        items.append(item)

    unplanned_orders = []
    for o in groww_orders:
        oid = str(_first(o, ("groww_order_id", "growwOrderId", "order_id", "orderId"), ""))
        ref = _first(o, ("order_reference_id", "orderReferenceId", "reference_id"))
        if oid in matched_order_ids or (ref is not None and str(ref) in matched_refs):
            continue
        unplanned_orders.append({
            "broker_order_id": oid or None,
            "order_reference_id": ref,
            "symbol": _first(o, ("trading_symbol", "tradingSymbol", "symbol")),
            "status": _first(o, ("order_status", "orderStatus", "status")),
            "note": "broker order has no matching planned order",
        })
    planned_refs = {str(_first(p, ("order_reference_id", "reference_id", "ref"))) for p in planned_orders
                    if _first(p, ("order_reference_id", "reference_id", "ref")) is not None}
    unplanned_trades = []
    for tr in groww_trades:
        oid = str(_first(tr, ("groww_order_id", "growwOrderId", "order_id", "orderId"), ""))
        if oid and oid not in matched_order_ids:
            unplanned_trades.append({
                "broker_order_id": oid,
                "quantity": _first(tr, ("quantity", "qty", "filled_quantity", "filledQuantity")),
                "price": _first(tr, ("price", "trade_price", "tradePrice", "average_price")),
                "note": "broker trade has no matched planned order",
            })

    statuses = [i["status"] for i in items]
    all_reconciled = bool(items) and all(s in ("RECONCILED", "REJECTED", "CANCELLED") for s in statuses) \
        and not unplanned_orders and not unplanned_trades and not any(i["assumed_fill"] for i in items)
    totals_out = {
        "buy_value_inr": round(totals["buy_value_inr"], 2),
        "sell_value_inr": round(totals["sell_value_inr"], 2),
        "buy_charges_inr": round(totals["buy_charges_inr"], 2),
        "sell_charges_inr": round(totals["sell_charges_inr"], 2),
        "charges_inr": round(totals["charges_inr"], 2),
    }
    return {
        "plan_version": PLAN_VERSION,
        "currency": CURRENCY,
        "source": "actual Groww order and trade responses only",
        "assumed_fills": False,
        "all_reconciled": all_reconciled,
        "counts": {s: statuses.count(s) for s in sorted(set(statuses))},
        "items": items,
        "unplanned_orders": unplanned_orders,
        "unplanned_trades": unplanned_trades,
        "planned_orders": len(planned_orders),
        "matched_orders": len(matched_order_ids),
        "planned_reference_count": len(planned_refs),
        "totals": totals_out,
        "note": (
            "Only broker trade rows count as fills. Pending or unverified orders are never "
            "treated as executed. Unplanned broker orders or trades are listed, not ignored."
        ),
    }


# ------------------------------------------------------------------ daily report


def daily_net_pnl_report(day: str, starting_equity: float,
                         reconciliation: Dict[str, Any],
                         open_positions_value: float = 0.0,
                         open_unrealized_pnl: float = 0.0,
                         plan: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Daily net P&L from reconciled actual executions, in INR.

    Net P&L = sell value - buy value - brokerage and taxes. If positions are
    still open, their value is reported separately and the day is flagged as
    not flat, so the realized net is not overstated as the final day result.
    """
    datetime.date.fromisoformat(day)
    cfg, _ = validate_plan(plan or {})
    totals = reconciliation.get("totals") or {}
    buy_value = float(totals.get("buy_value_inr", 0.0))
    sell_value = float(totals.get("sell_value_inr", 0.0))
    charges = float(totals.get("charges_inr", 0.0))
    open_value = float(open_positions_value)
    # Cash-flow accounting: cash spent on buys leaves the account, open positions
    # come back at market value, sells add cash, and charges are always a cost.
    gross = sell_value - buy_value + open_value
    net = round(gross - charges, 2)
    ending_equity = round(float(starting_equity) + net, 2)
    items = reconciliation.get("items") or []
    trades = [i for i in items if i.get("status") in ("RECONCILED", "PARTIAL", "OVERFILL")]
    reasons = []
    if reconciliation.get("unplanned_orders"):
        reasons.append("unplanned broker orders present")
    if reconciliation.get("unplanned_trades"):
        reasons.append("unplanned broker trades present")
    if any(i.get("status") in ("UNVERIFIED", "PENDING", "NOT_FOUND") for i in items):
        reasons.append("some planned orders are not confirmed by broker trade rows")
    if any(i.get("status") in ("OVERFILL", "PARTIAL") for i in items):
        reasons.append("fills do not match planned quantities")
    if float(open_positions_value) > 0:
        reasons.append("positions still open; day is not flat")
    limit = float(cfg["daily_loss_limit_inr"])
    loss_used = round(max(0.0, -min(net, 0.0)), 2)
    kill = ending_equity < float(cfg["kill_switch_equity_inr"]) - 1e-9
    report: Dict[str, Any] = {
        "report_type": "india_v3_daily_net_pnl",
        "plan_version": PLAN_VERSION,
        "date": day,
        "market": "india",
        "currency": CURRENCY,
        "broker": "groww",
        "exchange": cfg["exchange"],
        "segment": cfg["segment"],
        "product": cfg["product"],
        "mode": "PAPER" if cfg["paper"] else "AUTHORIZED_LIMITED",
        "starting_equity_inr": round(float(starting_equity), 2),
        "ending_equity_inr": ending_equity,
        "gross_pnl_inr": round(gross, 2),
        "charges_inr": round(charges, 2),
        "brokerage_and_taxes_inr": round(charges, 2),
        "net_pnl_inr": net,
        "buy_value_inr": round(buy_value, 2),
        "sell_value_inr": round(sell_value, 2),
        "reconciled_trades": len(trades),
        "planned_orders": reconciliation.get("planned_orders"),
        "reconciliation_clean": not reasons,
        "reconciliation_reasons": reasons,
        "assumed_fills": False,
        "open_positions_value_inr": round(float(open_positions_value), 2),
        "open_unrealized_pnl_inr": round(float(open_unrealized_pnl), 2),
        "daily_loss_limit_inr": limit,
        "daily_loss_used_inr": loss_used,
        "daily_loss_limit_breached": net <= -limit + 1e-9,
        "new_entries_allowed_after_close": not (kill or net <= -limit + 1e-9),
        "kill_switch_equity_inr": float(cfg["kill_switch_equity_inr"]),
        "kill_switch_active": kill,
        "reconciliation": reconciliation,
        "disclaimer": (
            "Not financial advice. Most day traders lose money. This report uses "
            "reconciled Groww order and trade data and includes estimated brokerage and taxes."
        ),
    }
    return report


def write_report(report: Dict[str, Any], path: str) -> Dict[str, Any]:
    env = build_envelope(
        "india_v3_daily_report", ",", "india", "reconciled Groww executions",
        report, data_as_of=report.get("date"), timezone_name="Asia/Kolkata",
        warnings=report.get("reconciliation_reasons") or [],
    )
    atomic_write_json(path, env)
    return env


# ------------------------------------------------------------------ CLI


def _read_list(path: Optional[str]) -> List[Dict[str, Any]]:
    if not path:
        return []
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if isinstance(doc, dict):
        for key in ("orders", "trades", "payload", "data", "items"):
            if key in doc:
                doc = doc[key]
                break
    if not isinstance(doc, list):
        raise IndiaV3Error("expected a JSON list in %s" % path)
    return doc


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="trader_core.india_v3",
                                description="Version 3 India plan validation and reporting (paper only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    pv = sub.add_parser("validate-plan", help="validate a Version 3 plan file")
    pv.add_argument("--plan", required=True)
    pv.add_argument("--json", action="store_true")
    al = sub.add_parser("allocate", help="size one slot within the caps")
    al.add_argument("--plan")
    al.add_argument("--symbol", required=True)
    al.add_argument("--price", type=float, required=True)
    al.add_argument("--equity", type=float, required=True)
    al.add_argument("--cash", type=float, required=True)
    al.add_argument("--open-symbols", default="")
    al.add_argument("--json", action="store_true")
    rc = sub.add_parser("reconcile", help="match planned orders with Groww orders and trades")
    rc.add_argument("--plan-orders", required=True)
    rc.add_argument("--groww-orders", default=None)
    rc.add_argument("--groww-trades", default=None)
    rc.add_argument("--write")
    rc.add_argument("--json", action="store_true")
    rp = sub.add_parser("report", help="build the daily net P&L report from reconciled executions")
    rp.add_argument("--plan", default=None)
    rp.add_argument("--day", required=True)
    rp.add_argument("--starting-equity", type=float, required=True)
    rp.add_argument("--plan-orders", required=True)
    rp.add_argument("--groww-orders", default=None)
    rp.add_argument("--groww-trades", default=None)
    rp.add_argument("--open-value", type=float, default=0.0)
    rp.add_argument("--open-unrealized", type=float, default=0.0)
    rp.add_argument("--write")
    rp.add_argument("--json", action="store_true")
    au = sub.add_parser("authorize", help="record explicit session authorization")
    au.add_argument("--date", required=True)
    au.add_argument("--typed", required=True, help="the user must type yes here")
    au.add_argument("--by", required=True)
    au.add_argument("--max-capital", type=float, default=MAX_CAPITAL_INR)
    au.add_argument("--max-loss", type=float, default=DAILY_LOSS_LIMIT_INR)
    au.add_argument("--symbols", default="")
    au.add_argument("--write")
    au.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        if a.cmd == "validate-plan":
            plan, warnings = load_plan(a.plan)
            out = {"valid": True, "plan": plan, "warnings": warnings}
            if a.json:
                print(json.dumps(out, indent=2))
            else:
                print("Plan valid: capital %.0f INR, %d slots, %.0f INR per slot, %.0f%% stop, "
                      "%.0f INR daily loss limit, kill switch below %.0f INR equity." % (
                          plan["max_capital_inr"], plan["max_slots"], plan["max_per_slot_inr"],
                          plan["stop_loss_pct"], plan["daily_loss_limit_inr"],
                          plan["kill_switch_equity_inr"]))
                for w in warnings:
                    print("warning: " + w)
            return 0
        if a.cmd == "allocate":
            plan, _ = load_plan(a.plan) if a.plan else validate_plan({})
            opens = [s.strip() for s in a.open_symbols.split(",") if s.strip()]
            out = allocate_slot(a.symbol, a.price, a.equity, a.cash, opens, plan)
            print(json.dumps(out, indent=2) if a.json else
                  "%s %s: %s %s" % (out["symbol"], out["status"],
                                    out["slot"].get("qty") if out["slot"] else 0, out["reasons"]))
            return 0 if out["allowed"] else 1
        if a.cmd == "reconcile":
            planned = _read_list(a.plan_orders)
            orders = _read_list(a.groww_orders)
            trades = _read_list(a.groww_trades)
            rec = reconcile_executions(planned, orders, trades)
            if a.write:
                env = build_envelope("india_v3_reconciliation", "", "india",
                                     "actual Groww order and trade responses only", rec,
                                     timezone_name="Asia/Kolkata")
                atomic_write_json(a.write, env)
            if a.json:
                print(json.dumps(rec, indent=2))
            else:
                for it in rec["items"]:
                    print("%-12s %-10s %-12s filled %d/%d" % (
                        it["symbol"], it["side"], it["status"], it["filled_qty"], it["planned_qty"]))
                print("All reconciled: %s" % rec["all_reconciled"])
            return 0
        if a.cmd == "report":
            plan, _ = load_plan(a.plan) if a.plan else validate_plan({})
            rec = reconcile_executions(_read_list(a.plan_orders), _read_list(a.groww_orders),
                                       _read_list(a.groww_trades), plan["product"])
            report = daily_net_pnl_report(a.day, a.starting_equity, rec, a.open_value,
                                          a.open_unrealized, plan)
            if a.write:
                write_report(report, a.write)
            if a.json:
                print(json.dumps(report, indent=2))
            else:
                print("Net P&L on %s: %.2f INR (gross %.2f, charges %.2f), ending equity %.2f INR" % (
                    a.day, report["net_pnl_inr"], report["gross_pnl_inr"],
                    report["charges_inr"], report["ending_equity_inr"]))
                print("Not financial advice.")
            return 0
        if a.cmd == "authorize":
            syms = [s.strip() for s in a.symbols.split(",") if s.strip()]
            auth = authorize_session(a.date, a.typed, a.by, a.max_capital, a.max_loss, syms)
            rec = auth.record()
            if a.write:
                env = build_envelope("india_v3_session_authorization", "", "india",
                                     "user explicit session authorization", rec,
                                     data_as_of=a.date, timezone_name="Asia/Kolkata")
                atomic_write_json(a.write, env)
            print(json.dumps(rec, indent=2) if a.json else
                  "Session %s authorized for one day only. Live execution stays disabled." % a.date)
            return 0
    except (IndiaV3Error, ValueError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
