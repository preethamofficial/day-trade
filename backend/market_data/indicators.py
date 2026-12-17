"""Deterministic technical indicators computed from OHLCV bars. No LLM calls."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.brokers.base import parse_timestamp


def _f(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def sma_series(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    total = 0.0
    for i, value in enumerate(values):
        total += float(value)
        if i >= period:
            total -= float(values[i - period])
        out.append(total / period if i >= period - 1 else None)
    return out


def sma_last(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    return sum(float(v) for v in values[-period:]) / period


def rsi_last(closes: List[float], period: int = 14) -> Optional[float]:
    if len(closes) < period + 1:
        return None
    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, len(closes)):
        change = float(closes[i]) - float(closes[i - 1])
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def atr_last(bars: List[Dict[str, Any]], period: int = 14) -> Optional[float]:
    if len(bars) < period + 1:
        return None
    trs: List[float] = []
    for i in range(1, len(bars)):
        high = _f(bars[i].get("high"))
        low = _f(bars[i].get("low"))
        prev_close = _f(bars[i - 1].get("close"))
        if high is None or low is None or prev_close is None:
            return None
        trs.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    value = sum(trs[:period]) / period
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def analyze_candles(bars: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Return indicator values and data quality details for a bar list."""
    clean: List[Dict[str, Any]] = []
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        o, h, l, c = (_f(bar.get("open")), _f(bar.get("high")), _f(bar.get("low")),
                      _f(bar.get("close")))
        v = _f(bar.get("volume")) or 0.0
        if None in (o, h, l, c) or c <= 0 or h < l or h < max(o, c) or l > min(o, c):
            continue
        clean.append({
            "time": bar.get("time"), "open": o, "high": h, "low": l, "close": c, "volume": v,
            "dt": parse_timestamp(bar.get("time")),
        })
    clean.sort(key=lambda b: b["dt"] or parse_timestamp(0))
    closes = [b["close"] for b in clean]
    result: Dict[str, Any] = {
        "bars_count": len(clean),
        "last_bar_time": clean[-1]["time"] if clean else None,
        "last_bar_dt": clean[-1]["dt"] if clean else None,
        "close": closes[-1] if closes else None,
        "prev_close": closes[-2] if len(closes) >= 2 else None,
    }
    if len(clean) < 20:
        return result
    sma9 = sma_last(closes, 9)
    sma20 = sma_last(closes, 20)
    rsi14 = rsi_last(closes, 14)
    atr14 = atr_last(clean, 14)
    volumes = [b["volume"] for b in clean]
    avg_volume = sum(volumes[-20:]) / 20.0 if len(volumes) >= 20 else sum(volumes) / max(len(volumes), 1)
    last_volume = volumes[-1]
    highs = [b["high"] for b in clean[-20:]]
    lows = [b["low"] for b in clean[-20:]]
    close = closes[-1]
    result.update({
        "sma9": round(sma9, 4) if sma9 is not None else None,
        "sma20": round(sma20, 4) if sma20 is not None else None,
        "rsi14": round(rsi14, 2) if rsi14 is not None else None,
        "atr14": round(atr14, 4) if atr14 is not None else None,
        "atr_pct": round(100.0 * atr14 / close, 3) if atr14 is not None and close else None,
        "avg_volume_20": round(avg_volume, 2),
        "last_volume": round(last_volume, 2),
        "volume_ratio": round(last_volume / avg_volume, 3) if avg_volume > 0 else 0.0,
        "high20": round(max(highs), 4),
        "low20": round(min(lows), 4),
        "momentum_5_pct": round(100.0 * (close / closes[-6] - 1.0), 3) if len(closes) >= 6 else None,
        "turnover_estimate_inr": round(avg_volume * close * 75.0, 2),
        "change_pct": round(100.0 * (close / closes[-2] - 1.0), 3) if len(closes) >= 2 else 0.0,
    })
    return result
