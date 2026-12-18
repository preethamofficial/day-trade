"""AI stock discovery engine.

Deterministic rules run on broker-supplied candles. The engine ranks eligible
NSE cash equities, sizes each slot through trader_core.india_v3.allocate_slot
so estimated charges stay inside the per-slot cap, and explains every accepted
and rejected candidate. It never fabricates prices and never places orders.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from trader_core.markets import get_profile, parse_hhmm, round_to_tick
from trader_core.india_v3 import allocate_slot

from backend.brokers.base import parse_timestamp
from backend.config.settings import Settings
from backend.errors import AppError, BrokerError
from backend.market_data.indicators import analyze_candles
from backend.risk.service import build_plan

IST = ZoneInfo("Asia/Kolkata")
PROFILE = get_profile("india")
TICK = PROFILE.tick_size

REASON_TEXT = {
    "MARKET_CLOSED": "NSE is closed. New entries are disabled until the market opens.",
    "OUTSIDE_ENTRY_WINDOW": "The current time is outside the configured entry window.",
    "EMERGENCY_STOP": "The emergency kill switch is active. New orders are blocked.",
    "DAILY_LOSS_LIMIT": "The daily loss limit is reached. New entries are blocked for today.",
    "KILL_SWITCH_EQUITY": "Equity is below the kill-switch threshold. New entries are blocked.",
    "DATA_STALE": "The latest candles are stale. No decision is made on stale data.",
    "DATA_FUTURE": "Candle timestamps are in the future. No decision is made on invalid data.",
    "INCOMPLETE_DATA": "There are not enough valid candles for a reliable analysis.",
    "DATA_UNAVAILABLE": "Market data is unavailable for this symbol.",
    "PRICE_ABOVE_SLOT_CAP": "One share costs more than the per-slot cap can hold after charges.",
    "PRICE_TOO_LOW": "Price is below the minimum analysis range.",
    "LOW_LIQUIDITY": "Estimated turnover is below the configured liquidity floor.",
    "VOLATILITY_TOO_LOW": "ATR volatility is too low for an intraday move.",
    "VOLATILITY_TOO_HIGH": "ATR volatility is too high for the configured stop policy.",
    "BELOW_LONG_AVERAGE": "Price is below the 20-bar average, so there is no long trend.",
    "NO_UPTREND": "The 9-bar average is below the 20-bar average.",
    "RSI_OUT_OF_RANGE": "RSI is outside the 45 to 75 momentum range.",
    "VOLUME_NOT_CONFIRMED": "Latest volume is below 1.1 times the 20-bar average.",
    "NOT_NEAR_BREAKOUT": "Price is more than 0.5 percent below the 20-bar high.",
    "NEGATIVE_MOMENTUM": "Five-bar momentum is negative.",
    "REWARD_RISK_TOO_LOW": "Reward-to-risk is below the configured minimum.",
    "SLOT_CAP_TOO_SMALL": "One share plus estimated charges does not fit in a slot.",
    "QUANTITY_EXCEEDS_SLOT_CAP": "The sized quantity exceeds the per-slot cap.",
    "INSUFFICIENT_CASH": "Available cash does not cover the order and charges.",
    "MAX_SLOTS": "All position slots are in use.",
    "DUPLICATE_POSITION": "A position in this symbol is already open.",
    "MAX_EXPOSURE_EXCEEDED": "The order would exceed the configured maximum exposure.",
    "MAX_TRADES_PER_DAY": "The daily trade limit is reached.",
    "MAX_ORDERS_PER_DAY": "The daily order limit is reached.",
}


def _minutes(hhmm: str) -> int:
    hh, mm = parse_hhmm(hhmm)
    return hh * 60 + mm


def _tick_price(value: float) -> float:
    return round(round_to_tick(PROFILE, float(value)), 2)


def _reject(symbol: str, row: Dict[str, str], reasons: List[str], indicators: Optional[Dict[str, Any]] = None,
            last_bar_time: Optional[str] = None) -> Dict[str, Any]:
    codes = list(dict.fromkeys(reasons))
    return {
        "symbol": symbol,
        "name": row.get("name", symbol),
        "sector": row.get("sector", "Unknown"),
        "reasons": codes,
        "explanation": [REASON_TEXT.get(code, code.replace("_", " ").capitalize() + ".") for code in codes],
        "close": indicators.get("close") if indicators else None,
        "rsi14": indicators.get("rsi14") if indicators else None,
        "volume_ratio": indicators.get("volume_ratio") if indicators else None,
        "last_bar_time": last_bar_time,
    }


def discover_opportunities(provider, config: Dict[str, Any], state: Dict[str, Any],
                           settings: Settings, symbols: List[Dict[str, str]],
                           *, counters: Optional[Dict[str, int]] = None,
                           emergency_stop: bool = False, max_proposals: int = 3) -> Dict[str, Any]:
    counters = counters or {}
    now = settings.now()
    now_ist = now.astimezone(IST)
    now_min = now_ist.hour * 60 + now_ist.minute
    market = provider.market_state()
    market_open = bool(market.get("is_open")) and market.get("status") == "OPEN"
    source = getattr(provider, "source", "broker")
    plan = build_plan(config)
    global_blocks: List[str] = []
    if not market_open:
        global_blocks.append("MARKET_CLOSED")
    start_min = _minutes(config["trading_start"])
    cutoff_min = _minutes(config["no_new_entries_after"])
    if not config.get("simulation_mode") and (now_min < start_min or now_min > cutoff_min):
        global_blocks.append("OUTSIDE_ENTRY_WINDOW")
    if emergency_stop:
        global_blocks.append("EMERGENCY_STOP")
    if state.get("daily_loss_breached"):
        global_blocks.append("DAILY_LOSS_LIMIT")
    if state.get("kill_switch_active"):
        global_blocks.append("KILL_SWITCH_EQUITY")
    open_symbols = list((state.get("open_positions_map") or {}).keys())
    if len(open_symbols) >= int(config["max_slots"]):
        global_blocks.append("MAX_SLOTS")
    if counters.get("orders_today", 0) >= int(config["max_orders_per_day"]):
        global_blocks.append("MAX_ORDERS_PER_DAY")
    if counters.get("trades_today", 0) >= int(config["max_trades_per_day"]):
        global_blocks.append("MAX_TRADES_PER_DAY")

    opportunities: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    data_times: List[datetime] = []
    fetched = 0
    fetch_errors = 0

    for row in symbols:
        symbol = str(row["symbol"]).upper()
        if symbol in open_symbols:
            # Existing positions are monitored separately, not rediscovered.
            continue
        try:
            bars = provider.fetch_candles(symbol, "5minute", 7)
            fetched += 1
        except (BrokerError, AppError) as exc:
            fetch_errors += 1
            rejected.append(_reject(symbol, row, ["DATA_UNAVAILABLE"],
                                    last_bar_time=None) | {"error": getattr(exc, "code", "DATA_UNAVAILABLE")})
            continue
        if not isinstance(bars, list) or len(bars) < 30:
            rejected.append(_reject(symbol, row, ["INCOMPLETE_DATA"]))
            continue
        ind = analyze_candles(bars)
        if ind.get("bars_count", 0) < 30 or ind.get("close") is None:
            rejected.append(_reject(symbol, row, ["INCOMPLETE_DATA"], ind, ind.get("last_bar_time")))
            continue
        last_dt = ind.get("last_bar_dt")
        if isinstance(last_dt, datetime):
            data_times.append(last_dt)
        last_iso = last_dt.astimezone(IST).isoformat() if isinstance(last_dt, datetime) else ind.get("last_bar_time")
        reasons: List[str] = []
        blocks: List[str] = list(global_blocks)

        if isinstance(last_dt, datetime):
            age_seconds = (now - last_dt).total_seconds()
            if age_seconds < -300:
                reasons.append("DATA_FUTURE")
            elif market_open and age_seconds > settings.max_candle_age_minutes * 60:
                blocks.append("DATA_STALE")

        close = float(ind["close"])
        sma9 = ind.get("sma9")
        sma20 = ind.get("sma20")
        rsi = ind.get("rsi14")
        atr = ind.get("atr14")
        atr_pct = ind.get("atr_pct")
        vol_ratio = ind.get("volume_ratio") or 0.0
        high20 = ind.get("high20")
        momentum5 = ind.get("momentum_5_pct")
        turnover = ind.get("turnover_estimate_inr") or 0.0

        if sma9 is None or sma20 is None or rsi is None or atr is None or atr_pct is None or high20 is None:
            reasons.append("INCOMPLETE_DATA")
        else:
            if close < 10.0:
                reasons.append("PRICE_TOO_LOW")
            if close > float(config["max_per_slot_inr"]):
                reasons.append("PRICE_ABOVE_SLOT_CAP")
            if turnover < float(settings.min_turnover_inr):
                reasons.append("LOW_LIQUIDITY")
            if atr_pct < 0.2:
                reasons.append("VOLATILITY_TOO_LOW")
            if atr_pct > 6.0:
                reasons.append("VOLATILITY_TOO_HIGH")
            if close <= sma20:
                reasons.append("BELOW_LONG_AVERAGE")
            if sma9 <= sma20:
                reasons.append("NO_UPTREND")
            if rsi < 45.0 or rsi > 75.0:
                reasons.append("RSI_OUT_OF_RANGE")
            if vol_ratio < 1.1:
                reasons.append("VOLUME_NOT_CONFIRMED")
            if close < high20 * 0.995:
                reasons.append("NOT_NEAR_BREAKOUT")
            if momentum5 is None or momentum5 <= -1.0:
                reasons.append("NEGATIVE_MOMENTUM")

        if reasons:
            rejected.append(_reject(symbol, row, reasons, ind, last_iso))
            continue

        # Build the proposed long trade with a stop no wider than policy and ATR-aware.
        entry = round(close, 2)
        policy_stop = entry * (1.0 - float(config["stop_loss_pct"]) / 100.0)
        atr_stop = entry - 1.5 * float(atr)
        stop = _tick_price(max(policy_stop, atr_stop))
        if stop >= entry:
            stop = _tick_price(entry - TICK)
        target = _tick_price(entry * (1.0 + float(config["take_profit_pct"]) / 100.0))
        if target <= entry:
            target = _tick_price(entry + TICK)
        risk_per_share = round(entry - stop, 2)
        reward = round(target - entry, 2)
        rr = round(reward / risk_per_share, 3) if risk_per_share > 0 else 0.0
        effective_stop_pct = round(100.0 * risk_per_share / entry, 3)
        if rr < float(config["min_reward_risk"]) - 1e-9:
            rejected.append(_reject(symbol, row, ["REWARD_RISK_TOO_LOW"], ind, last_iso) |
                            {"risk_reward": rr})
            continue

        alloc = allocate_slot(symbol, entry, state["equity_inr"], state["available_cash_inr"],
                              open_symbols, plan)
        slot = alloc.get("slot") or {}
        qty = int(slot.get("qty", 0))
        sizing_reasons: List[str] = []
        if not alloc.get("allowed") or qty <= 0:
            sizing_reasons.extend(alloc.get("reasons") or ["SLOT_CAP_TOO_SMALL"])
            if not sizing_reasons:
                sizing_reasons.append("SLOT_CAP_TOO_SMALL")
        if qty * entry > float(config["max_exposure_inr"]) + 1e-9:
            sizing_reasons.append("MAX_EXPOSURE_EXCEEDED")
        sizing_reasons = list(dict.fromkeys(sizing_reasons))
        if sizing_reasons:
            rejected.append(_reject(symbol, row, sizing_reasons, ind, last_iso) |
                            {"risk_reward": rr})
            continue

        # Positive explanations for accepted candidates.
        positive = [
            "Price %.2f is above the 20-bar average %.2f." % (entry, sma20),
            "The 9-bar average %.2f is above the 20-bar average %.2f." % (sma9, sma20),
            "RSI %.1f is in the 45 to 75 momentum range." % rsi,
            "Latest volume is %.2fx the 20-bar average." % vol_ratio,
            "Price is within 0.5 percent of the 20-bar high %.2f." % high20,
            "Estimated turnover %.1f crore INR clears the liquidity floor." % (turnover / 1e7),
            "Stop %.2f is %.2f percent below entry, inside the %.1f percent policy."
            % (stop, effective_stop_pct, config["stop_loss_pct"]),
            "Target %.2f gives reward-to-risk %.2f." % (target, rr),
            "Quantity %d costs %.2f INR including estimated entry and exit charges, inside the %.0f INR slot cap."
            % (qty, slot.get("total_outlay_inr", 0.0), plan["max_per_slot_inr"]),
        ]
        score = round(
            25.0 * max(0.0, 100.0 * (sma9 / sma20 - 1.0))
            + 20.0 * max(0.0, 100.0 * (close / sma20 - 1.0))
            + 15.0 * min(vol_ratio, 3.0)
            + 0.3 * (rsi - 50.0)
            - 2.0 * atr_pct,
            3,
        )
        allowed = not blocks
        opportunities.append({
            "symbol": symbol,
            "name": row.get("name", symbol),
            "sector": row.get("sector", "Unknown"),
            "score": score,
            "signal": "BUY_CANDIDATE",
            "status": "ELIGIBLE" if allowed else "BLOCKED",
            "allowed": allowed,
            "reasons": positive,
            "blocking_reasons": list(dict.fromkeys(blocks)),
            "blocking_explanation": [REASON_TEXT.get(c, c) for c in dict.fromkeys(blocks)],
            "indicators": {
                "close": round(close, 2), "sma9": round(sma9, 2), "sma20": round(sma20, 2),
                "rsi14": round(rsi, 2), "atr14": round(atr, 2), "atr_pct": round(atr_pct, 3),
                "volume_ratio": round(vol_ratio, 2), "high20": round(high20, 2),
                "low20": ind.get("low20"), "momentum_5_pct": momentum5,
                "turnover_estimate_inr": round(turnover, 2), "bars_count": ind.get("bars_count"),
                "last_bar_time": last_iso,
            },
            "proposed": {
                "side": "BUY",
                "entry_price": entry,
                "stop_loss": stop,
                "take_profit": target,
                "qty": qty,
                "position_value_inr": round(qty * entry, 2),
                "total_outlay_inr": slot.get("total_outlay_inr"),
                "estimated_charges_inr": round(
                    float(slot.get("buy_charges_inr", 0.0)) + float(slot.get("reserved_sell_charges_inr", 0.0)), 2),
                "buy_charges_inr": slot.get("buy_charges_inr"),
                "reserved_sell_charges_inr": slot.get("reserved_sell_charges_inr"),
                "risk_per_share_inr": risk_per_share,
                "planned_max_loss_inr": slot.get("planned_max_loss_inr"),
                "effective_stop_loss_pct": effective_stop_pct,
                "take_profit_pct": float(config["take_profit_pct"]),
                "risk_reward": rr,
            },
        })

    opportunities.sort(key=lambda o: (o["allowed"], o["score"]), reverse=True)
    selected = 0
    for opp in opportunities:
        if opp["allowed"] and selected < max_proposals:
            opp["selected_for_proposal"] = True
            selected += 1
        else:
            opp["selected_for_proposal"] = False
    for idx, opp in enumerate(opportunities, start=1):
        opp["rank"] = idx

    eligible_count = sum(1 for o in opportunities if o["allowed"])
    data_as_of = max(data_times).astimezone(now.tzinfo).isoformat() if data_times else None
    if global_blocks:
        summary = (
            "%d scanned, %d signal candidates, %d eligible. New entries are blocked: %s."
            % (fetched, len(opportunities), eligible_count,
               ", ".join(REASON_TEXT.get(b, b) for b in dict.fromkeys(global_blocks)))
        )
    else:
        summary = (
            "%d scanned, %d signal candidates, %d eligible and ranked. Up to %d pass to proposals."
            % (fetched, len(opportunities), eligible_count, min(max_proposals, eligible_count))
        )
    return {
        "source": source,
        "data_as_of": data_as_of,
        "data_fresh": "DATA_STALE" not in global_blocks,
        "market": market,
        "market_open": market_open,
        "tradable": not global_blocks,
        "global_blocks": list(dict.fromkeys(global_blocks)),
        "global_block_explanation": [REASON_TEXT.get(b, b) for b in dict.fromkeys(global_blocks)],
        "candidates_total": len(symbols),
        "fetched": fetched,
        "fetch_errors": fetch_errors,
        "signal_candidates": len(opportunities),
        "eligible_count": eligible_count,
        "rejected_count": len(rejected),
        "opportunities": opportunities,
        "rejected": rejected,
        "summary": summary,
        "strategy": config["trading_style"],
        "strategy_note": (
            "AI here means deterministic analysis rules on broker data, not a language model. "
            "No order is placed without backend risk checks and authorization."
        ),
    }
