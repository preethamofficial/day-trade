"""Local paper simulator: virtual broker, strategy engine, daily report.

This module never calls a broker, an exchange or the network. It is the
default execution environment for automated strategy tests.

Rules are explicit and deterministic:
  - signals use closed candles only; a breakout at bar i fills at bar i+1 open
  - stop is checked before target inside one bar (conservative assumption)
  - gaps fill at the bar open when it is worse than the stop or target
  - fees and slippage are configurable and applied on both sides
  - daily limits block NEW entries only; open positions keep being managed
  - every decision, including no-trade decisions, is recorded
"""

from __future__ import annotations

import csv
import math
import os
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import SCHEMA_VERSION
from .markets import get_profile, is_trading_day, parse_hhmm
from .workspace import atomic_write_json, build_envelope, utc_now

RULE_VERSION = "sim-1.0"
EPS = 1e-9


class SimError(Exception):
    pass


class DataQualityError(SimError):
    pass


def _num(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def make_config(**overrides: Any) -> Dict[str, Any]:
    cfg: Dict[str, Any] = {
        "market": "india",
        "currency": None,
        "starting_cash": 10000.0,
        "symbols": [],
        "fee_bps": 2.0,
        "min_fee": 0.0,
        "slippage_bps": 5.0,
        "position_pct": 25.0,
        "risk_per_trade_pct": None,
        "stop_pct": 1.0,
        "target_r": 1.5,
        "breakout_lookback": 5,
        "max_holding_bars": 12,
        "max_concurrent_positions": 2,
        "max_trades_per_day": 5,
        "max_daily_loss_pct": 3.0,
        "max_daily_drawdown_pct": 3.0,
        "cooldown_bars_after_loss": 2,
        "no_trade_windows": [],
        "entry_start": None,
        "eod_flat_time": "15:15",
        "lot_size": 1,
        "min_price": 1.0,
        "partial_fill_ratio": 1.0,
        "reject_symbols": [],
        "max_data_age_seconds": 0,
        "kill_switch": False,
        "kill_switch_policy": "manage_existing",
        "including_fees_in_stop_distance": True,
        "bar_minutes": 5,
        "max_per_slot": None,
        "max_slots": None,
        "max_daily_loss": None,
        "min_equity_kill_switch": None,
        "charge_model": None,
    }
    cfg.update(overrides)
    prof = get_profile(cfg.get("market"))
    cfg["market"] = prof.key
    if not cfg.get("currency"):
        cfg["currency"] = prof.currency
    if cfg["stop_pct"] <= 0 or cfg["target_r"] <= 0:
        raise SimError("stop_pct and target_r must be positive")
    if cfg["starting_cash"] <= 0:
        raise SimError("starting_cash must be positive")
    if cfg["partial_fill_ratio"] <= 0 or cfg["partial_fill_ratio"] > 1:
        raise SimError("partial_fill_ratio must be in (0, 1]")
    if cfg["lot_size"] < 1:
        raise SimError("lot_size must be at least 1")
    if cfg["breakout_lookback"] < 2:
        raise SimError("breakout_lookback must be at least 2")
    for key in ("max_per_slot", "max_slots", "max_daily_loss", "min_equity_kill_switch"):
        if cfg.get(key) is not None and (not isinstance(cfg[key], (int, float))
                                         or isinstance(cfg[key], bool) or cfg[key] <= 0):
            raise SimError("%s must be a positive number or null" % key)
    if cfg.get("charge_model") not in (None, "india_intraday"):
        raise SimError("charge_model must be null or india_intraday")
    return cfg


# ---------------------------------------------------------------- candles


def parse_candle(bar: Dict[str, Any], tz, bar_minutes: int = 5) -> Dict[str, Any]:
    """Validate one OHLCV bar. Returns a normalized dict or raises ValueError."""
    if not isinstance(bar, dict):
        raise ValueError("candle is not an object")
    raw_t = bar.get("time", bar.get("t", bar.get("timestamp")))
    if raw_t is None:
        raise ValueError("candle has no time")
    if isinstance(raw_t, (int, float)):
        t = datetime.fromtimestamp(float(raw_t), tz=timezone.utc).astimezone(tz)
    else:
        text = str(raw_t).strip().replace("Z", "+00:00")
        try:
            t = datetime.fromisoformat(text)
        except ValueError:
            raise ValueError("bad candle time %r" % (raw_t,))
        if t.tzinfo is None:
            t = t.replace(tzinfo=tz)
        else:
            t = t.astimezone(tz)
    o, h, l, c = (_num(bar.get(k)) for k in ("open", "high", "low", "close"))
    v = _num(bar.get("volume", 0)) or 0.0
    if any(x is None for x in (o, h, l, c)):
        raise ValueError("candle has a non-numeric OHLC value")
    if min(o, h, l, c) <= 0:
        raise ValueError("candle prices must be positive")
    if h < max(o, c) - EPS or l > min(o, c) + EPS or l > h + EPS:
        raise ValueError("candle OHLC is inconsistent")
    if v < 0:
        raise ValueError("candle volume is negative")
    received = bar.get("received_at")
    recv_dt = None
    if received is not None:
        recv_dt = datetime.fromisoformat(str(received).replace("Z", "+00:00"))
        if recv_dt.tzinfo is None:
            recv_dt = recv_dt.replace(tzinfo=timezone.utc)
    return {
        "time": t,
        "open": o, "high": h, "low": l, "close": c, "volume": v,
        "close_time": t + timedelta(minutes=bar_minutes),
        "received_at": recv_dt,
    }


def clean_candles(bars: Iterable[Dict[str, Any]], tz, bar_minutes: int = 5) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
    """Return (clean bars sorted by time, warnings, errors). Duplicates dropped."""
    warnings: List[str] = []
    errors: List[str] = []
    parsed = []
    for i, bar in enumerate(bars):
        try:
            parsed.append(parse_candle(bar, tz, bar_minutes))
        except ValueError as exc:
            errors.append("bar %d skipped: %s" % (i, exc))
    parsed.sort(key=lambda b: b["time"])
    clean = []
    seen = set()
    duplicates = 0
    for b in parsed:
        key = b["time"]
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        clean.append(b)
    if duplicates:
        warnings.append("dropped %d duplicate candle(s)" % duplicates)
    if errors:
        warnings.append("skipped %d malformed candle(s)" % len(errors))
    gaps = 0
    for a, b in zip(clean, clean[1:]):
        delta = (b["time"] - a["time"]).total_seconds() / 60.0
        if delta > bar_minutes:
            gaps += 1
    if gaps:
        warnings.append("%d gap(s) in candles (no prices were filled in)" % gaps)
    return clean, warnings, errors


# ---------------------------------------------------------------- paper broker


class PaperBroker:
    """Virtual cash, positions, orders and fills. No network code exists here."""

    MODE = "PAPER"

    def __init__(self, starting_cash: float, fee_bps: float = 0.0, min_fee: float = 0.0,
                 slippage_bps: float = 0.0, lot_size: int = 1, charge_model: Optional[str] = None):
        if starting_cash <= 0:
            raise SimError("starting_cash must be positive")
        self.charge_model = charge_model
        self.starting_cash = float(starting_cash)
        self.cash = float(starting_cash)
        self.fee_bps = float(fee_bps)
        self.min_fee = float(min_fee)
        self.slippage_bps = float(slippage_bps)
        self.lot_size = int(lot_size)
        self.positions: Dict[str, Dict[str, float]] = {}
        self.orders: List[Dict[str, Any]] = []
        self.fills: List[Dict[str, Any]] = []
        self.closed_trades: List[Dict[str, Any]] = []
        self.realized_gross = 0.0
        self.total_fees = 0.0
        self.total_slippage = 0.0
        self._seq = 0

    def assert_paper_only(self) -> bool:
        return self.MODE == "PAPER"

    def _fee(self, notional: float, side: str = "buy") -> float:
        if self.charge_model == "india_intraday":
            from .charges import side_charges
            return round(side_charges(side, abs(notional))["total_inr"], 4)
        return round(max(self.min_fee, abs(notional) * self.fee_bps / 10000.0), 4)

    def _slip(self, price: float, side: str) -> float:
        adj = self.slippage_bps / 10000.0
        return price * (1.0 + adj) if side == "buy" else price * (1.0 - adj)

    def mark_to_market(self, prices: Dict[str, float]) -> Dict[str, float]:
        value = 0.0
        unreal = 0.0
        for sym, pos in self.positions.items():
            px = float(prices.get(sym, pos["avg_cost"]))
            value += px * pos["qty"]
            unreal += (px - pos["avg_cost"]) * pos["qty"]
        return {"cash": round(self.cash, 4), "positions_value": round(value, 4),
                "equity": round(self.cash + value, 4), "unrealized_pnl": round(unreal, 4)}

    def submit(self, symbol: str, side: str, qty: int, price: float, timestamp: Any,
               reason: str = "", reject: bool = False, partial_ratio: float = 1.0,
               exit_reason: Optional[str] = None) -> Dict[str, Any]:
        """Create one simulated order and try to fill it. Returns the order record."""
        self._seq += 1
        order_id = "SIM-%05d" % self._seq
        ts = timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp)
        order: Dict[str, Any] = {
            "order_id": order_id, "symbol": symbol, "side": side, "qty": int(qty),
            "requested_qty": int(qty), "filled_qty": 0, "price": round(float(price), 6),
            "avg_fill_price": None, "status": "NEW", "fees": 0.0, "slippage": 0.0,
            "timestamp": ts, "reason": reason, "mode": self.MODE,
            "exit_reason": exit_reason,
        }
        self.orders.append(order)
        if side not in ("buy", "sell"):
            order["status"] = "REJECTED"; order["reject_reason"] = "bad side"
            return order
        if qty <= 0 or qty % self.lot_size != 0:
            order["status"] = "REJECTED"; order["reject_reason"] = "qty must be a positive multiple of lot size"
            return order
        if reject:
            order["status"] = "REJECTED"; order["reject_reason"] = "simulated broker rejection"
            return order
        fill_qty = int(qty)
        if partial_ratio < 1.0:
            fill_qty = int(math.floor(qty * partial_ratio / self.lot_size) * self.lot_size)
            if fill_qty < self.lot_size:
                fill_qty = self.lot_size if qty >= self.lot_size else 0
        if fill_qty <= 0:
            order["status"] = "REJECTED"; order["reject_reason"] = "nothing could be filled"
            return order
        fill_price = round(self._slip(float(price), side), 6)
        notional = fill_price * fill_qty
        fee = self._fee(notional, side)
        slip_cost = round(abs(fill_price - float(price)) * fill_qty, 4)
        if side == "buy":
            cost = notional + fee
            if cost > self.cash + EPS:
                order["status"] = "REJECTED"
                order["reject_reason"] = "insufficient virtual cash"
                return order
            self.cash -= cost
            pos = self.positions.get(symbol)
            if pos:
                total_qty = pos["qty"] + fill_qty
                pos["avg_cost"] = (pos["avg_cost"] * pos["qty"] + notional + fee) / total_qty
                pos["qty"] = total_qty
            else:
                self.positions[symbol] = {"qty": float(fill_qty), "avg_cost": (notional + fee) / fill_qty,
                                          "opened_at": ts, "entry_price": fill_price,
                                          "entry_fee": fee, "bars_held": 0}
        else:
            pos = self.positions.get(symbol)
            if not pos or pos["qty"] + EPS < fill_qty:
                order["status"] = "REJECTED"
                order["reject_reason"] = "cannot sell more than held"
                return order
            proceeds = notional - fee
            self.cash += proceeds
            gross = (fill_price - pos["entry_price"]) * fill_qty
            entry_fee_part = pos.get("entry_fee", 0.0) * (fill_qty / pos["qty"]) if pos["qty"] else 0.0
            net = gross - entry_fee_part - fee
            self.realized_gross += gross
            self.closed_trades.append({
                "symbol": symbol, "qty": fill_qty, "entry_price": round(pos["entry_price"], 6),
                "exit_price": fill_price, "entry_time": pos.get("opened_at"),
                "exit_time": ts, "gross_pnl": round(gross, 4), "fees": round(entry_fee_part + fee, 4),
                "net_pnl": round(net, 4), "bars_held": pos.get("bars_held", 0),
                "exit_reason": exit_reason or "signal",
            })
            pos["qty"] -= fill_qty
            if pos["qty"] <= EPS:
                del self.positions[symbol]
        self.total_fees += fee
        self.total_slippage += slip_cost
        order.update({"filled_qty": fill_qty, "avg_fill_price": fill_price, "fees": round(fee, 4),
                      "slippage": round(slip_cost, 4),
                      "status": "FILLED" if fill_qty == qty else "PARTIAL"})
        fill = {"order_id": order_id, "symbol": symbol, "side": side, "qty": fill_qty,
                "price": fill_price, "fees": round(fee, 4), "timestamp": ts,
                "notional": round(notional, 4)}
        if side == "sell":
            fill["realized_net"] = round(net, 4)
        self.fills.append(fill)
        return order

    def snapshot(self) -> Dict[str, Any]:
        return {
            "mode": self.MODE, "starting_cash": self.starting_cash,
            "cash": round(self.cash, 4),
            "positions": {k: dict(v) for k, v in self.positions.items()},
            "order_count": len(self.orders), "fill_count": len(self.fills),
            "closed_trade_count": len(self.closed_trades),
            "realized_gross": round(self.realized_gross, 4),
            "total_fees": round(self.total_fees, 4),
            "total_slippage": round(self.total_slippage, 4),
            "closed_trades": [dict(t) for t in self.closed_trades],
        }


# ---------------------------------------------------------------- strategy engine


def _hhmm(text: str) -> time:
    hh, mm = parse_hhmm(text)
    return time(hh, mm)


def _in_window(t: time, start: str, end: str) -> bool:
    return _hhmm(start) <= t < _hhmm(end)


class StrategyEngine:
    """Deterministic breakout strategy on closed candles, in paper mode only."""

    def __init__(self, config: Dict[str, Any]):
        self.cfg = make_config(**(config or {}))
        self.profile = get_profile(self.cfg["market"])
        self.broker = PaperBroker(
            self.cfg["starting_cash"], self.cfg["fee_bps"], self.cfg["min_fee"],
            self.cfg["slippage_bps"], self.cfg["lot_size"], self.cfg.get("charge_model"),
        )
        if self.cfg.get("max_slots") is not None:
            self._max_positions = min(int(self.cfg["max_concurrent_positions"]),
                                      int(self.cfg["max_slots"]))
        else:
            self._max_positions = int(self.cfg["max_concurrent_positions"])
        self.decisions: List[Dict[str, Any]] = []
        self.daily_stats: Dict[str, Dict[str, Any]] = {}
        self.session_reports: List[Dict[str, Any]] = []

    # -- helpers
    def _record(self, ts: datetime, symbol: str, action: str, reason: str,
                price: Optional[float] = None, **extra: Any) -> None:
        row = {"timestamp": ts.isoformat(), "symbol": symbol, "action": action,
               "reason": reason, "price": price, "rule_version": RULE_VERSION}
        row.update(extra)
        self.decisions.append(row)

    def _day_stats(self, day: str) -> Dict[str, Any]:
        st = self.daily_stats.get(day)
        if st is None:
            st = {"date": day, "trades_opened": 0, "trades_closed": 0, "blocked": 0,
                  "skipped": 0, "stale_data": 0, "rejected_orders": 0,
                  "realized_net": 0.0, "fees": 0.0, "peak_equity": self.broker.cash,
                  "max_drawdown": 0.0, "signals": 0, "evaluated": 0,
                  "cooldown_until": -1, "entry_lock_reason": None}
            self.daily_stats[day] = st
        return st

    def _size(self, price: float, stop_distance: float, equity: float, cash: float) -> int:
        lot = self.cfg["lot_size"]
        if self.cfg.get("risk_per_trade_pct"):
            budget = equity * float(self.cfg["risk_per_trade_pct"]) / 100.0
            qty = int(math.floor(budget / stop_distance)) if stop_distance > 0 else 0
        else:
            budget = equity * float(self.cfg["position_pct"]) / 100.0
            qty = int(math.floor(budget / price))
        qty = (qty // lot) * lot
        cap = self.cfg.get("max_per_slot")
        if cap is not None:
            qty = min(qty, int(math.floor(float(cap) / max(price, EPS))) // lot * lot)
            est_buy = self.broker._slip(price, "buy")
            while qty > 0:
                notional = qty * est_buy
                if notional + self.broker._fee(notional, "buy") <= float(cap) + EPS:
                    break
                qty -= lot
        # affordability includes fees and slippage
        cost_per_share = price * (1.0 + self.cfg["slippage_bps"] / 10000.0)
        max_afford = int(math.floor(cash / max(cost_per_share, EPS)))
        max_afford = (max_afford // lot) * lot
        return max(0, min(qty, max_afford))

    # -- main entry
    def run(self, candles: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
        """Run the strategy session by session on the supplied candles."""
        if not isinstance(candles, dict) or not candles:
            raise SimError("candles must be a non-empty {symbol: [bars]} object")
        symbols = list(self.cfg.get("symbols") or list(candles.keys()))
        prepared: Dict[str, List[Dict[str, Any]]] = {}
        data_warnings: Dict[str, List[str]] = {}
        data_errors: Dict[str, List[str]] = {}
        for sym in symbols:
            raw = candles.get(sym)
            if raw is None:
                data_warnings[sym] = ["no candle data supplied"]
                continue
            clean, warnings, errors = clean_candles(raw, self.profile.tz(), self.cfg["bar_minutes"])
            prepared[sym.upper()] = clean
            data_warnings[sym.upper()] = warnings
            data_errors[sym.upper()] = errors

        # Group all bars by local session date
        by_day: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        for sym, bars in prepared.items():
            for b in bars:
                day = b["time"].astimezone(self.profile.tz()).date().isoformat()
                by_day.setdefault(day, {}).setdefault(sym, []).append(b)

        for day in sorted(by_day):
            self._run_day(day, by_day[day])

        return self._result(data_warnings, data_errors)

    def _run_day(self, day: str, day_bars: Dict[str, List[Dict[str, Any]]]) -> None:
        tz = self.profile.tz()
        d = date.fromisoformat(day)
        st = self._day_stats(day)
        day_start_equity = self.broker.mark_to_market({})["equity"]
        self._record(datetime.combine(d, time(0, 0), tzinfo=tz), "*", "session_start", "paper session starts",
                     paper=True, rule_version=RULE_VERSION)

        if not is_trading_day(self.profile, d, tuple(self.cfg.get("market_holidays") or ())):
            st["session_closed"] = True
            self._record(datetime.combine(d, time(0, 0), tzinfo=tz), "*", "session_skip",
                         "not a trading day for %s" % self.profile.name)
            self._write_session_report(day, st, day_start_equity, [])
            return

        # kill switch: block new entries; optional close-all at first bar open
        killed = bool(self.cfg.get("kill_switch"))
        if killed:
            st["entry_lock_reason"] = "KILL_SWITCH"
            self._record(datetime.combine(d, time(0, 0), tzinfo=tz), "*", "kill_switch",
                         "kill switch active: no new entries")
        kill_eq = self.cfg.get("min_equity_kill_switch")
        if kill_eq is not None and day_start_equity < float(kill_eq) - EPS:
            st["kill_switch_equity_hit"] = True
            st["entry_lock_reason"] = "KILL_SWITCH_EQUITY"
            self._record(datetime.combine(d, time(0, 0), tzinfo=tz), "*", "kill_switch_equity",
                         "equity %.2f below kill switch %.2f: no new entries"
                         % (day_start_equity, float(kill_eq)))

        # Merge events: (time, symbol, index) for every bar
        events: List[Tuple[datetime, str, int]] = []
        for sym, bars in day_bars.items():
            for i, b in enumerate(bars):
                events.append((b["time"], sym, i))
        events.sort(key=lambda e: (e[0], e[1]))

        pending: Dict[str, Dict[str, Any]] = {}  # symbol -> pending entry order info
        last_prices: Dict[str, float] = {}
        bar_index = -1
        bar_sequence = sorted({e[0] for e in events})

        for ts, sym, idx in events:
            bars = day_bars[sym]
            b = bars[idx]
            local_t = ts.astimezone(tz).time()
            if idx == 0:
                st["peak_equity"] = max(st["peak_equity"], self.broker.mark_to_market(last_prices)["equity"])
            last_prices[sym] = b["close"]
            # equity kill switch: block new entries when equity falls below the floor
            if kill_eq is not None and not st.get("kill_switch_equity_hit"):
                eq_check = self.broker.mark_to_market(last_prices)["equity"]
                if eq_check < float(kill_eq) - EPS:
                    st["kill_switch_equity_hit"] = True
                    st["entry_lock_reason"] = "KILL_SWITCH_EQUITY"
                    self._record(ts, "*", "kill_switch_equity",
                                 "equity %.2f below kill switch %.2f: no new entries"
                                 % (eq_check, float(kill_eq)))
            # track per-position bars held
            pos = self.broker.positions.get(sym)
            if pos is not None:
                pos["bars_held"] = int(pos.get("bars_held", 0)) + 1

            exited_now = False
            # 1) pending entry fills at this bar's open
            if sym in pending:
                pend = pending.pop(sym)
                if st.get("entry_lock_reason") in ("KILL_SWITCH", "KILL_SWITCH_EQUITY"):
                    st["blocked"] += 1
                    self._record(ts, sym, "entry_blocked", st["entry_lock_reason"], b["open"])
                else:
                    eq_snap = self.broker.mark_to_market(last_prices)
                    entry_price = b["open"]
                    stop_dist = entry_price * self.cfg["stop_pct"] / 100.0
                    qty = self._size(entry_price, stop_dist, eq_snap["equity"], self.broker.cash)
                    if qty <= 0:
                        st["skipped"] += 1
                        self._record(ts, sym, "entry_skipped", "insufficient virtual cash or size below lot",
                                     entry_price)
                    else:
                        order = self.broker.submit(sym, "buy", qty, entry_price, ts, reason=pend["reason"],
                                                   reject=sym in set(self.cfg.get("reject_symbols") or []),
                                                   partial_ratio=self.cfg["partial_fill_ratio"])
                        if order["status"] in ("FILLED", "PARTIAL"):
                            fill_price = order["avg_fill_price"]
                            stop = fill_price * (1.0 - self.cfg["stop_pct"] / 100.0)
                            target = fill_price + self.cfg["target_r"] * (fill_price - stop)
                            self.broker.positions[sym].update({
                                "stop": stop, "target": target, "entry_bar_index": idx,
                                "bars_held": 0, "entry_order_id": order["order_id"],
                            })
                            st["trades_opened"] += 1
                            self._record(ts, sym, "entry_filled", pend["reason"], fill_price,
                                         qty=order["filled_qty"], stop=round(stop, 6),
                                         target=round(target, 6), order_id=order["order_id"],
                                         status=order["status"])
                            if order["status"] == "PARTIAL":
                                self._record(ts, sym, "partial_fill",
                                             "only %d of %d filled" % (order["filled_qty"], order["qty"]))
                        else:
                            st["rejected_orders"] += 1
                            self._record(ts, sym, "entry_rejected", order.get("reject_reason", "rejected"),
                                         entry_price)

            # 2) manage open position on this bar
            pos = self.broker.positions.get(sym)
            if pos is not None and not (pos.get("entry_bar_index") == idx and ts == bars[idx]["time"]
                                        and pos.get("bars_held", 0) == 0 and False):
                exit_reason = None
                exit_price = None
                stop = pos["stop"]
                target = pos["target"]
                held = pos.get("bars_held", 0)
                eod_dt = datetime.combine(d, _hhmm(self.cfg["eod_flat_time"]), tzinfo=tz)
                bar_close_dt = b["close_time"]
                if pos.get("entry_bar_index") == idx:
                    pass  # entered at this bar's open; still check stop/target on the same bar
                if b["open"] <= stop:
                    exit_reason, exit_price = "stop_gap", b["open"]
                elif b["low"] <= stop:
                    exit_reason, exit_price = "stop", stop
                elif b["open"] >= target:
                    exit_reason, exit_price = "target_gap", b["open"]
                elif b["high"] >= target:
                    exit_reason, exit_price = "target", target
                elif held >= self.cfg["max_holding_bars"]:
                    exit_reason, exit_price = "max_holding", b["close"]
                elif bar_close_dt >= eod_dt or idx == len(bars) - 1:
                    exit_reason, exit_price = ("eod_flat" if bar_close_dt >= eod_dt else "end_of_data"), b["close"]
                elif killed and self.cfg.get("kill_switch_policy") == "close_all":
                    exit_reason, exit_price = "kill_switch_close", b["close"]
                if exit_reason:
                    qty_held = int(pos["qty"])
                    before = self.broker.total_fees
                    order = self.broker.submit(sym, "sell", qty_held, exit_price, ts,
                                               reason=exit_reason, exit_reason=exit_reason)
                    if order["status"] in ("FILLED", "PARTIAL"):
                        trade = self.broker.closed_trades[-1]
                        st["trades_closed"] += 1
                        st["realized_net"] = round(st["realized_net"] + trade["net_pnl"], 4)
                        st["fees"] = round(st["fees"] + (self.broker.total_fees - before), 4)
                        self._record(ts, sym, "exit_filled", exit_reason, order["avg_fill_price"],
                                     qty=order["filled_qty"], net_pnl=trade["net_pnl"],
                                     order_id=order["order_id"])
                        exited_now = True
                        if trade["net_pnl"] < 0 and int(self.cfg["cooldown_bars_after_loss"]) > 0:
                            st["cooldown_until"] = idx + int(self.cfg["cooldown_bars_after_loss"])
                        if (st["realized_net"] <= -self._daily_loss_limit(day_start_equity) + EPS
                                and not st.get("entry_lock_reason")):
                            st["entry_lock_reason"] = "DAILY_LOSS_LIMIT"
                    else:
                        st["rejected_orders"] += 1
                        self._record(ts, sym, "exit_rejected", order.get("reject_reason", "rejected"))

            # 3) evaluate new entry on the closed bar (fills at next bar open)
            if sym in self.broker.positions or sym in pending or exited_now:
                continue
            st["evaluated"] += 1
            if len(bars) < self.cfg["breakout_lookback"] + 2 or idx < self.cfg["breakout_lookback"]:
                continue
            if idx >= len(bars) - 1:
                # no next bar to fill at; do not open at the close
                continue
            if idx <= st["cooldown_until"]:
                st["blocked"] += 1
                self._record(ts, sym, "entry_blocked", "COOLDOWN_AFTER_LOSS", b["close"])
                continue
            if st.get("entry_lock_reason"):
                st["skipped"] += 1
                self._record(ts, sym, "entry_blocked", st["entry_lock_reason"], b["close"])
                continue
            # daily loss limit and drawdown limit: block NEW entries only
            eq_snap = self.broker.mark_to_market(last_prices)
            daily_loss_limit = self._daily_loss_limit(day_start_equity)
            if st["realized_net"] <= -daily_loss_limit + EPS:
                st["entry_lock_reason"] = "DAILY_LOSS_LIMIT"
                st["blocked"] += 1
                self._record(ts, sym, "entry_blocked", "DAILY_LOSS_LIMIT", b["close"])
                continue
            drawdown_limit = day_start_equity * self.cfg["max_daily_drawdown_pct"] / 100.0
            dd = day_start_equity + st["realized_net"] - eq_snap["equity"] - st["realized_net"]
            peak_dd = st["peak_equity"] - eq_snap["equity"]
            current_dd = max(peak_dd, -st["realized_net"])
            st["max_drawdown"] = round(max(st["max_drawdown"], current_dd), 4)
            if current_dd >= drawdown_limit - EPS:
                st["entry_lock_reason"] = "MAX_DAILY_DRAWDOWN"
                st["blocked"] += 1
                self._record(ts, sym, "entry_blocked", "MAX_DAILY_DRAWDOWN", b["close"])
                continue
            if st["trades_opened"] >= self.cfg["max_trades_per_day"]:
                st["blocked"] += 1
                self._record(ts, sym, "entry_blocked", "MAX_TRADES_PER_DAY", b["close"])
                continue
            if self.cfg["entry_start"] and local_t < _hhmm(self.cfg["entry_start"]):
                self._record(ts, sym, "entry_wait", "before entry_start", b["close"])
                continue
            eod_t = _hhmm(self.cfg["eod_flat_time"])
            if local_t >= eod_t:
                self._record(ts, sym, "entry_blocked", "AFTER_EOD_FLAT", b["close"])
                continue
            blocked_window = None
            for w in self.cfg.get("no_trade_windows") or []:
                if _in_window(local_t, w[0], w[1]):
                    blocked_window = w
                    break
            if blocked_window:
                st["blocked"] += 1
                self._record(ts, sym, "entry_blocked", "NO_TRADE_WINDOW", b["close"],
                             window=list(blocked_window))
                continue
            # freshness check on the decision bar
            if self.cfg["max_data_age_seconds"] and b.get("received_at") is not None:
                age = (b["close_time"] - b["received_at"]).total_seconds()
                if age > self.cfg["max_data_age_seconds"]:
                    st["stale_data"] += 1
                    st["blocked"] += 1
                    self._record(ts, sym, "entry_blocked", "DATA_STALE", b["close"],
                                 age_seconds=int(age))
                    continue
            # breakout signal on closed candles only
            look = self.cfg["breakout_lookback"]
            prior_high = max(x["high"] for x in bars[idx - look:idx])
            prev_high = (max(x["high"] for x in bars[idx - look - 1:idx - 1])
                         if idx - look - 1 >= 0 else None)
            if b["close"] > prior_high + EPS and (prev_high is None or bars[idx - 1]["close"] <= prev_high + EPS):
                if b["close"] < self.cfg["min_price"]:
                    st["skipped"] += 1
                    self._record(ts, sym, "entry_skipped", "price below min_price", b["close"])
                    continue
                if len([1 for p in pending]) + len(self.broker.positions) >= self._max_positions:
                    st["blocked"] += 1
                    self._record(ts, sym, "entry_blocked", "MAX_CONCURRENT_POSITIONS", b["close"])
                    continue
                st["signals"] += 1
                pending[sym] = {"reason": "breakout", "signal_bar": ts.isoformat()}
                self._record(ts, sym, "entry_signal", "close broke prior %d-bar high" % look,
                             b["close"], prior_high=round(prior_high, 6))

        # End of session: any pending entries are cancelled
        for sym, pend in pending.items():
            self._record(datetime.combine(d, time(23, 59), tzinfo=tz), sym, "entry_cancelled",
                         "no next bar before session end")
        # Close any remaining position at last known price (safety net)
        for sym in list(self.broker.positions.keys()):
            pos = self.broker.positions[sym]
            px = last_prices.get(sym, pos.get("entry_price"))
            order = self.broker.submit(sym, "sell", int(pos["qty"]), px,
                                       datetime.combine(d, time(23, 59), tzinfo=tz),
                                       reason="session_end_close", exit_reason="session_end_close")
            if order["status"] in ("FILLED", "PARTIAL"):
                trade = self.broker.closed_trades[-1]
                st["trades_closed"] += 1
                st["realized_net"] = round(st["realized_net"] + trade["net_pnl"], 4)
                st["fees"] = round(st["fees"] + order["fees"], 4)
        self._write_session_report(day, st, day_start_equity, last_prices)

    def _write_session_report(self, day: str, st: Dict[str, Any], start_equity: float,
                              last_prices: Dict[str, float]) -> None:
        m = self.broker.mark_to_market(last_prices)
        trades_today = [t for t in self.broker.closed_trades
                        if str(t.get("exit_time", "")).startswith(day)]
        wins = [t["net_pnl"] for t in trades_today if t["net_pnl"] > 0]
        losses = [t["net_pnl"] for t in trades_today if t["net_pnl"] < 0]
        gross_profit = sum(wins)
        gross_loss = -sum(losses)
        net = round(sum(t["net_pnl"] for t in trades_today), 4)
        ending_equity = round(self.broker.cash + m["positions_value"], 4)
        self.session_reports.append({
            "date": day,
            "market": self.profile.key,
            "currency": self.cfg["currency"],
            "timezone": self.profile.timezone,
            "rule_version": RULE_VERSION,
            "mode": self.paper_label,
            "starting_equity": round(start_equity, 4),
            "ending_equity": ending_equity,
            "ending_cash": round(self.broker.cash, 4),
            "realized_pnl_gross": round(sum(t["gross_pnl"] for t in trades_today), 4),
            "fees": round(sum(t["fees"] for t in trades_today), 4),
            "realized_pnl_net": net,
            "unrealized_pnl": round(m["unrealized_pnl"], 4),
            "return_pct": round(100.0 * net / start_equity, 4) if start_equity else 0.0,
            "trades": len(trades_today),
            "trades_opened": st["trades_opened"],
            "trades_closed": st["trades_closed"],
            "signals": st["signals"],
            "evaluated_bars": st["evaluated"],
            "blocked": st["blocked"],
            "skipped": st["skipped"],
            "rejected_orders": st["rejected_orders"],
            "stale_data_incidents": st["stale_data"],
            "win_rate": round(len(wins) / len(trades_today), 4) if trades_today else None,
            "avg_win": round(sum(wins) / len(wins), 4) if wins else None,
            "avg_loss": round(sum(losses) / len(losses), 4) if losses else None,
            "profit_factor": round(gross_profit / gross_loss, 4) if gross_loss > 0 else None,
            "expectancy": round(net / len(trades_today), 4) if trades_today else None,
            "max_drawdown": st["max_drawdown"],
            "daily_loss_limit": round(self._daily_loss_limit(start_equity), 4),
            "daily_loss_limit_used_pct": round(
                100.0 * max(0.0, -net) / self._daily_loss_limit(start_equity), 2)
            if self._daily_loss_limit(start_equity) > 0 else 0.0,
            "kill_switch_equity": self.cfg.get("min_equity_kill_switch"),
            "kill_switch_equity_hit": bool(st.get("kill_switch_equity_hit")),
            "max_per_slot": self.cfg.get("max_per_slot"),
            "max_slots": self.cfg.get("max_slots"),
            "best_trade": round(max((t["net_pnl"] for t in trades_today), default=0.0), 4),
            "worst_trade": round(min((t["net_pnl"] for t in trades_today), default=0.0), 4),
            "entry_locked": st.get("entry_lock_reason"),
            "trades_detail": trades_today,
            "statistically_meaningful": len(trades_today) >= 30,
        })

    def _daily_loss_limit(self, start_equity: float) -> float:
        if self.cfg.get("max_daily_loss") is not None:
            return float(self.cfg["max_daily_loss"])
        return float(start_equity) * float(self.cfg["max_daily_loss_pct"]) / 100.0

    @property
    def paper_label(self) -> str:
        return "PAPER (local simulator)"

    def _result(self, data_warnings: Dict[str, List[str]], data_errors: Dict[str, List[str]]) -> Dict[str, Any]:
        snap = self.broker.snapshot()
        all_trades = self.broker.closed_trades
        wins = [t["net_pnl"] for t in all_trades if t["net_pnl"] > 0]
        losses = [t["net_pnl"] for t in all_trades if t["net_pnl"] < 0]
        net = round(sum(t["net_pnl"] for t in all_trades), 4)
        reconciliation = {
            "starting_cash": self.broker.starting_cash,
            "ending_cash": snap["cash"],
            "closed_trades_net_sum": net,
            "cash_change": round(snap["cash"] - self.broker.starting_cash, 4),
            "difference": round((snap["cash"] - self.broker.starting_cash) - net, 4),
            "reconciled": abs((snap["cash"] - self.broker.starting_cash) - net) < 0.05,
        }
        return {
            "rule_version": RULE_VERSION,
            "mode": self.paper_label,
            "market": self.profile.key,
            "currency": self.cfg["currency"],
            "starting_cash": self.broker.starting_cash,
            "config": dict(self.cfg),
            "sessions": self.session_reports,
            "closed_trades": [dict(t) for t in all_trades],
            "orders": [dict(o) for o in self.broker.orders],
            "fills": [dict(f) for f in self.broker.fills],
            "decisions": self.decisions,
            "data_warnings": data_warnings,
            "data_errors": data_errors,
            "summary": {
                "trades": len(all_trades),
                "wins": len(wins), "losses": len(losses),
                "win_rate": round(len(wins) / len(all_trades), 4) if all_trades else None,
                "gross_pnl": round(sum(t["gross_pnl"] for t in all_trades), 4),
                "fees": snap["total_fees"],
                "net_pnl": net,
                "avg_win": round(sum(wins) / len(wins), 4) if wins else None,
                "avg_loss": round(sum(losses) / len(losses), 4) if losses else None,
                "profit_factor": round(sum(wins) / -sum(losses), 4) if losses else None,
                "expectancy": round(net / len(all_trades), 4) if all_trades else None,
                "ending_cash": snap["cash"],
                "open_positions": snap["positions"],
                "total_slippage": snap["total_slippage"],
                "statistically_meaningful": len(all_trades) >= 30,
            },
            "reconciliation": reconciliation,
            "broker_snapshot": snap,
            "disclaimer": (
                "Simulation on historical or fixture candles, not a prediction and not "
                "financial advice. Simulated results do not guarantee future performance."
            ),
        }


# ---------------------------------------------------------------- reports


def build_daily_report(result: Dict[str, Any], session_date: Optional[str] = None) -> Dict[str, Any]:
    sessions = result.get("sessions", [])
    if session_date:
        sessions = [s for s in sessions if s["date"] == session_date]
    if not sessions:
        raise SimError("no session report for date %s" % session_date)
    s = dict(sessions[-1])
    s["disclaimer"] = result.get("disclaimer")
    s["data_warnings"] = result.get("data_warnings", {})
    s["reconciliation"] = result.get("reconciliation", {})
    return s


def write_daily_report(report: Dict[str, Any], out_dir: str, stem: Optional[str] = None) -> Dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    stem = stem or "daily-report-%s" % report.get("date", "unknown")
    json_path = os.path.join(out_dir, stem + ".json")
    csv_path = os.path.join(out_dir, stem + ".csv")
    md_path = os.path.join(out_dir, stem + ".md")
    envelope = build_envelope(
        "daily_report", report.get("market", "us"), report.get("market", "us"),
        "local paper simulator", report, data_as_of=report.get("date"),
        timezone_name=report.get("timezone", "UTC"),
    )
    # expose the report at the envelope's payload plus key top-level fields for readers
    for k in ("date", "mode", "currency", "rule_version"):
        envelope[k] = report.get(k)
    atomic_write_json(json_path, envelope)
    rows = report.get("trades_detail", []) or []
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        fields = ["symbol", "qty", "entry_time", "exit_time", "entry_price", "exit_price",
                  "gross_pnl", "fees", "net_pnl", "bars_held", "exit_reason"]
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow(row)
    lines = [
        "# Daily paper-trading report: %s" % report.get("date"),
        "",
        "- Mode: **%s**" % report.get("mode"),
        "- Market: %s (%s), currency %s, timezone %s" % (
            report.get("market"), report.get("rule_version"), report.get("currency"), report.get("timezone")),
        "- Starting virtual equity: %s" % report.get("starting_equity"),
        "- Ending virtual equity: %s" % report.get("ending_equity"),
        "- Realized P&L gross / fees / net: %s / %s / %s" % (
            report.get("realized_pnl_gross"), report.get("fees"), report.get("realized_pnl_net")),
        "- Unrealized P&L: %s" % report.get("unrealized_pnl"),
        "- Trades: %s (win rate %s), profit factor %s, expectancy %s" % (
            report.get("trades"), report.get("win_rate"), report.get("profit_factor"), report.get("expectancy")),
        "- Max drawdown: %s; daily loss limit used: %s%%" % (
            report.get("max_drawdown"), report.get("daily_loss_limit_used_pct")),
        "- Blocked / skipped / rejected: %s / %s / %s; stale data incidents: %s" % (
            report.get("blocked"), report.get("skipped"), report.get("rejected_orders"),
            report.get("stale_data_incidents")),
        "",
        "## Notes",
        "",
        "- This is a simulation, not a prediction and not financial advice.",
        "- A trade count of %s is %s for statistical conclusions." % (
            report.get("trades"),
            "large enough to examine but still small" if report.get("statistically_meaningful")
            else "too small"),
        "- Next: check the trade ledger, blocked decisions and data warnings above before tuning any rule.",
    ]
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return {"json": json_path, "csv": csv_path, "md": md_path}


# ---------------------------------------------------------------- walk-forward


def split_sessions(dates: List[str], train: int, validation: int, test: int) -> Dict[str, List[str]]:
    dates = sorted(dates)
    if train <= 0 or validation < 0 or test <= 0:
        raise SimError("train and test sizes must be positive; validation may be zero")
    if len(dates) < train + validation + test:
        raise SimError("not enough sessions (%d) for train %d + validation %d + test %d"
                       % (len(dates), train, validation, test))
    out = {"train": dates[:train], "validation": dates[train:train + validation], "test": []}
    out["test"] = dates[train + validation:train + validation + test]
    out["unused"] = dates[train + validation + test:]
    return out


def walk_forward(candles: Dict[str, List[Dict[str, Any]]], config: Dict[str, Any],
                 train: int, validation: int, test: int) -> Dict[str, Any]:
    """Chronological split. Rules are fixed; nothing is tuned on the test slice."""
    prof = get_profile(config.get("market", "india"))
    tz = prof.tz()
    days = set()
    for bars in candles.values():
        for bar in bars:
            try:
                c = parse_candle(bar, tz, int(config.get("bar_minutes", 5)))
            except ValueError:
                continue
            days.add(c["time"].date().isoformat())
    parts = split_sessions(sorted(days), train, validation, test)
    segments = {}
    for name in ("train", "validation", "test"):
        wanted = set(parts[name])
        subset = {}
        for sym, bars in candles.items():
            keep = []
            for bar in bars:
                try:
                    c = parse_candle(bar, tz, int(config.get("bar_minutes", 5)))
                except ValueError:
                    continue
                if c["time"].date().isoformat() in wanted:
                    keep.append(bar)
            subset[sym] = keep
        if not any(subset.values()):
            segments[name] = {"sessions": 0, "summary": None}
            continue
        seg_cfg = dict(config)
        seg_cfg["starting_cash"] = config.get("starting_cash", 10000.0)
        res = StrategyEngine(seg_cfg).run(subset)
        segments[name] = {
            "sessions": len(parts[name]),
            "dates": parts[name],
            "summary": res["summary"],
            "reconciliation": res["reconciliation"],
            "in_sample": name != "test",
        }
    return {
        "rule_version": RULE_VERSION,
        "split": parts,
        "segments": segments,
        "out_of_sample": segments.get("test", {}).get("summary"),
        "note": (
            "Train and validation are in-sample. Test is out-of-sample and must not be used "
            "for tuning. Fees, slippage and results depend on the supplied candles and config."
        ),
    }
