"""Trade plan estimator.

Turns the user's choices into clear numbers before any test trade runs:
total trades, amount per trade, maximum loss per trade, estimated charges,
best case, expected case and worst case. Charges use the shared Groww MIS
schedule in trader_core. All values are estimates for paper trading only.
"""

from __future__ import annotations

from typing import Any, Dict

from trader_core import charges as charges_core
from trader_core.india_v3 import DAILY_LOSS_LIMIT_INR, MAX_PER_SLOT_INR, STOP_LOSS_PCT

from backend.errors import AppError


def _num(raw: Dict[str, Any], key: str, default: float, lo: float, hi: float) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AppError("%s must be a number." % key, "PLAN_INVALID", 422)
    value = float(value)
    if value < lo - 1e-9 or value > hi + 1e-9:
        raise AppError("%s must be between %s and %s." % (key, lo, hi), "PLAN_INVALID", 422)
    return value


def _int(raw: Dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
        raise AppError("%s must be a whole number." % key, "PLAN_INVALID", 422)
    value = int(value)
    if value < lo or value > hi:
        raise AppError("%s must be between %d and %d." % (key, lo, hi), "PLAN_INVALID", 422)
    return value


def _max_buy_value(budget: float) -> float:
    """Largest buy value whose buy value plus buy charges fits inside the budget."""
    lo, hi = 0.0, float(budget)
    for _ in range(40):
        mid = (lo + hi) / 2.0
        ch = charges_core.side_charges("buy", mid, "MIS")
        if mid + ch["total_inr"] <= budget + 1e-9:
            lo = mid
        else:
            hi = mid
    return round(lo, 2)


def _round(value: float, digits: int = 2) -> float:
    return round(float(value) + 1e-9, digits)


def estimate_trade_plan(raw: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
    """Estimate outcome scenarios for a user-defined intraday trade plan."""
    raw = raw or {}
    capital = float(config["max_capital_inr"])
    configured_slot = float(config["max_per_slot_inr"])
    configured_trades = int(config["max_trades_per_day"])
    daily_limit = float(config["daily_loss_limit_inr"])
    drawdown = float(config["max_drawdown_pct"])

    trades = _int(raw, "trades_per_day", min(configured_trades, 5), 1, 20)
    per_trade = _num(raw, "per_trade_inr", min(configured_slot, 500.0), 25.0, MAX_PER_SLOT_INR)
    if per_trade > configured_slot + 1e-9:
        raise AppError(
            "per_trade_inr cannot be above your configured maximum per slot of %.2f INR. "
            "Raise the configuration limit first." % configured_slot,
            "PLAN_INVALID", 422,
        )
    stop_pct = _num(raw, "stop_loss_pct", float(config["stop_loss_pct"]), 0.5, STOP_LOSS_PCT)
    target_pct = _num(raw, "take_profit_pct", float(config["take_profit_pct"]), 0.5, 25.0)
    win_rate = _num(raw, "win_rate_pct", 50.0, 0.0, 100.0)
    slippage_bps = _num(raw, "slippage_bps", 5.0, 0.0, 100.0)
    loss_cap = _num(raw, "daily_loss_limit_inr", daily_limit, 1.0, DAILY_LOSS_LIMIT_INR)
    if loss_cap > daily_limit + 1e-9:
        raise AppError("daily_loss_limit_inr cannot exceed your configured daily loss limit.",
                       "PLAN_INVALID", 422)

    slip = 1.0 + slippage_bps / 10000.0
    buy_value = _max_buy_value(per_trade)
    if buy_value <= 0:
        raise AppError("per_trade_inr is too small to cover one buy and its charges.", "PLAN_INVALID", 422)
    buy_value = _round(buy_value)
    buy_ch = charges_core.side_charges("buy", buy_value * slip, "MIS")
    buy_value_with_slip = _round(buy_value * slip)

    target_value = _round(buy_value_with_slip * (1.0 + target_pct / 100.0))
    stop_value = _round(buy_value_with_slip * (1.0 - stop_pct / 100.0))
    sell_target = charges_core.side_charges("sell", target_value, "MIS")
    sell_stop = charges_core.side_charges("sell", stop_value, "MIS")

    charges_target = _round(buy_ch["total_inr"] + sell_target["total_inr"])
    charges_stop = _round(buy_ch["total_inr"] + sell_stop["total_inr"])
    gross_profit = _round(target_value - buy_value_with_slip)
    gross_loss = _round(buy_value_with_slip - stop_value)
    net_profit = _round(gross_profit - charges_target)
    net_loss = _round(gross_loss + charges_stop)
    reward_risk = _round(net_profit / net_loss, 2) if net_loss > 0 else 0.0
    max_loss_pct = _round(100.0 * net_loss / capital, 2) if capital else 0.0

    total_trade_value = _round(buy_value_with_slip * trades)
    total_outlay = _round(per_trade * trades)
    total_charges_best = _round(charges_target * trades)
    total_charges_worst = _round(charges_stop * trades)

    best_net = _round(net_profit * trades)
    worst_net_raw = _round(-net_loss * trades)
    worst_net = max(worst_net_raw, -_round(loss_cap, 2))
    wins = trades * win_rate / 100.0
    losses = trades - wins
    expected_net = _round(wins * net_profit - losses * net_loss)
    expected_charges = _round(wins * charges_target + losses * charges_stop)
    kill_floor = _round(capital * (1.0 - drawdown / 100.0))
    ending_best = _round(capital + best_net)
    ending_expected = _round(capital + expected_net)
    ending_worst = _round(capital + worst_net)

    def scenario(key: str, label: str, won: float, lost: float, net: float, charges: float,
                 ending: float) -> Dict[str, Any]:
        return {
            "key": key, "label": label,
            "trades_won": round(won, 2), "trades_lost": round(lost, 2),
            "net_pnl_inr": net, "estimated_charges_inr": charges,
            "return_on_capital_pct": _round(100.0 * net / capital, 2) if capital else 0.0,
            "ending_equity_inr": ending,
        }

    return {
        "inputs": {
            "capital_inr": _round(capital), "trades_per_day": trades,
            "per_trade_inr": _round(per_trade), "stop_loss_pct": _round(stop_pct, 3),
            "take_profit_pct": _round(target_pct, 3), "win_rate_pct": _round(win_rate, 2),
            "slippage_bps": _round(slippage_bps, 2), "daily_loss_limit_inr": _round(loss_cap),
            "max_per_slot_inr": _round(configured_slot), "max_trades_per_day": configured_trades,
        },
        "per_trade": {
            "budget_inr": _round(per_trade),
            "invest_value_inr": buy_value_with_slip,
            "estimated_buy_charges_inr": _round(buy_ch["total_inr"]),
            "estimated_target_charges_inr": _round(sell_target["total_inr"]),
            "estimated_stop_charges_inr": _round(sell_stop["total_inr"]),
            "estimated_charges_if_target_inr": charges_target,
            "estimated_charges_if_stop_inr": charges_stop,
            "target_value_inr": target_value,
            "stop_value_inr": stop_value,
            "gross_profit_if_target_inr": gross_profit,
            "net_profit_if_target_inr": net_profit,
            "net_loss_if_stop_inr": net_loss,
            "reward_risk_after_charges": reward_risk,
            "max_loss_pct_of_capital": max_loss_pct,
        },
        "totals": {
            "trades": trades,
            "total_trade_value_inr": total_trade_value,
            "total_outlay_inr": total_outlay,
            "capital_covers_one_batch": total_outlay <= capital + 1e-9,
            "estimated_charges_best_inr": total_charges_best,
            "estimated_charges_worst_inr": total_charges_worst,
            "best_case_profit_inr": best_net,
            "expected_profit_inr": expected_net,
            "max_loss_if_all_stops_inr": _round(-worst_net_raw),
            "max_loss_allowed_today_inr": _round(-worst_net),
            "kill_switch_equity_floor_inr": kill_floor,
        },
        "scenarios": [
            scenario("best", "Best case: every trade reaches target", trades, 0,
                     best_net, total_charges_best, ending_best),
            scenario("expected", "Expected case at %.0f%% win rate" % win_rate, wins, losses,
                     expected_net, expected_charges, ending_expected),
            scenario("worst", "Worst case: every trade hits stop, capped by daily loss limit",
                     0, trades, worst_net, total_charges_worst, ending_worst),
        ],
        "notes": [
            "All values are estimates for paper trading. They are not a promise of profit.",
            "Charges use the Groww MIS intraday schedule with %.0f bps simulated slippage." % slippage_bps,
            "The daily loss limit and the kill-switch floor stop new entries when reached.",
            "The simulator market uses simulated prices. Real broker prices can differ.",
        ],
    }


__all__ = ["estimate_trade_plan"]
