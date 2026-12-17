"""NSE cash-equity charges estimator for the Version 3 India plan.

Rates reflect Groww's published intraday and delivery schedule checked on
2026-12-16. They are an estimate for planning and paper simulation only.
Always check the contract note from your broker: rates can change, and
Groww's auto square-off fee (if the broker closes an MIS position for you)
is NOT included in this estimate.

Intraday (MIS) equity, NSE:
  brokerage       lower of 20 INR or 0.1 percent of turnover per order,
                  with the small-order floor: if that is under 5 INR, charge
                  the lower of 5 INR or 2.5 percent of turnover
  STT             0.025 percent on the sell side only
  stamp duty      0.003 percent on the buy side only
  exchange txn    0.00297 percent on both sides
  IPFT            0.0001 percent on both sides
  SEBI            0.0001 percent on both sides
  GST             18 percent on brokerage + exchange txn + IPFT + SEBI
  DP charges      none for intraday

Delivery (CNC) equity, NSE:
  STT             0.1 percent on both sides
  stamp duty      0.015 percent on the buy side only
  DP charges      16.5 INR plus GST on the sell side
"""

from __future__ import annotations

from typing import Any, Dict, List

CURRENCY = "INR"
RATES_CHECKED = "2026-12-16"
CHARGES_NOTE = (
    "Estimate only, based on Groww's published NSE equity charges checked on "
    "2026-12-16. Brokerage and tax rates can change and your contract note is "
    "the final record. Groww's auto square-off fee is not included."
)


def _round2(x: float) -> float:
    return round(float(x) + 1e-9, 2)


def brokerage(turnover: float) -> float:
    """Groww equity brokerage for one executed order."""
    turnover = max(0.0, float(turnover))
    if turnover <= 0:
        return 0.0
    if turnover < 1.0:
        return 0.0
    base = min(20.0, turnover * 0.001)
    if base < 5.0:
        base = min(5.0, turnover * 0.025)
    return base


def side_charges(side: str, turnover: float, product: str = "MIS") -> Dict[str, Any]:
    """Charges for one side (buy or sell) of one order. All amounts in INR."""
    side_l = str(side or "").strip().lower()
    if side_l not in ("buy", "sell"):
        raise ValueError("side must be buy or sell")
    product_u = str(product or "MIS").upper()
    if product_u not in ("MIS", "CNC"):
        raise ValueError("product must be MIS (intraday) or CNC (delivery)")
    turnover = round(max(0.0, float(turnover)), 4)
    intraday = product_u == "MIS"

    brok = brokerage(turnover)
    if intraday:
        stt = turnover * 0.00025 if side_l == "sell" else 0.0
        stamp = turnover * 0.00003 if side_l == "buy" else 0.0
    else:
        stt = turnover * 0.001
        stamp = turnover * 0.00015 if side_l == "buy" else 0.0
    exchange_txn = turnover * 0.0000297
    ipft = turnover * 0.000001
    sebi = turnover * 0.000001
    gst_base = brok + exchange_txn + ipft + sebi
    gst = gst_base * 0.18
    dp = 0.0
    if not intraday and side_l == "sell":
        dp = 16.5 * 1.18

    components = {
        "brokerage": brok,
        "stt": stt,
        "stamp_duty": stamp,
        "exchange_txn": exchange_txn,
        "ipft": ipft,
        "sebi": sebi,
        "gst": gst,
        "dp": dp,
    }
    total = sum(components.values())
    out: Dict[str, Any] = {
        "side": side_l,
        "product": product_u,
        "turnover_inr": _round2(turnover),
        "currency": CURRENCY,
        "rates_checked": RATES_CHECKED,
    }
    for k, v in components.items():
        out[k + "_inr"] = _round2(v)
    out["total_inr"] = _round2(total)
    out["net_cash_flow_inr"] = _round2(
        -turnover - total if side_l == "buy" else turnover - total
    )
    out["note"] = CHARGES_NOTE
    return out


def round_trip_charges(buy_value: float, sell_value: float, product: str = "MIS") -> Dict[str, Any]:
    """Total estimated charges for a buy order and a sell order."""
    buy = side_charges("buy", buy_value, product)
    sell = side_charges("sell", sell_value, product)
    keys = ("brokerage", "stt", "stamp_duty", "exchange_txn", "ipft", "sebi", "gst", "dp")
    breakdown = {k + "_inr": _round2(buy[k + "_inr"] + sell[k + "_inr"]) for k in keys}
    total = buy["total_inr"] + sell["total_inr"]
    out: Dict[str, Any] = {
        "currency": CURRENCY,
        "product": str(product).upper(),
        "buy_value_inr": _round2(buy_value),
        "sell_value_inr": _round2(sell_value),
        "buy_charges_inr": buy["total_inr"],
        "sell_charges_inr": sell["total_inr"],
        "total_inr": _round2(total),
        "breakdown": breakdown,
        "rates_checked": RATES_CHECKED,
        "note": CHARGES_NOTE,
    }
    return out


def charges_schedule() -> Dict[str, Any]:
    """Machine-readable summary of the rates used by this module."""
    return {
        "currency": CURRENCY,
        "rates_checked": RATES_CHECKED,
        "intraday_mis": {
            "brokerage": "lower of INR 20 or 0.1% of turnover; floor lower of INR 5 or 2.5% when under INR 5",
            "stt": "0.025% on sell only",
            "stamp_duty": "0.003% on buy only",
            "exchange_txn": "0.00297% both sides (NSE)",
            "ipft": "0.0001% both sides (NSE)",
            "sebi": "0.0001% both sides",
            "gst": "18% on brokerage + exchange txn + IPFT + SEBI",
            "dp": "none",
        },
        "delivery_cnc": {
            "brokerage": "same as intraday",
            "stt": "0.1% both sides",
            "stamp_duty": "0.015% on buy only",
            "exchange_txn": "0.00297% both sides (NSE)",
            "ipft": "0.0001% both sides (NSE)",
            "sebi": "0.0001% both sides",
            "gst": "18% on brokerage + exchange txn + IPFT + SEBI",
            "dp": "INR 16.5 plus 18% GST on sell",
        },
        "exclusions": ["Groww auto square-off fee", "Demat AMC", "any broker plan discount"],
        "note": CHARGES_NOTE,
    }


__all__ = ["brokerage", "side_charges", "round_trip_charges", "charges_schedule",
           "CHARGES_NOTE", "RATES_CHECKED"]
