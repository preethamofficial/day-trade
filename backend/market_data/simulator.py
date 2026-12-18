"""Simulated practice market data for local testing.

This source is used only when the user turns on Practice simulator mode. It
never touches a broker. Every response is labeled simulated so the paper
trading simulator, AI analysis and UI can show its true source. Prices are
deterministic functions of the symbol and the current time, so a restart does
not change the history for the same moment.
"""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from trader_core.markets import get_profile, session_state, round_to_tick

IST = ZoneInfo("Asia/Kolkata")
PROFILE = get_profile("india")
SOURCE = "simulator"
SWING = 0.035
PERIOD_SECONDS = 180.0


def _seed(symbol: str) -> int:
    return int(hashlib.sha256(str(symbol).upper().encode("utf-8")).hexdigest()[:8], 16)


def base_price(symbol: str) -> float:
    """Stable starting price between 90 and 310 INR for each symbol."""
    return round(90.0 + (_seed(symbol) % 22000) / 100.0, 2)


def live_price(symbol: str, now: datetime) -> float:
    """Deterministic wave around the base price. The wave period is 3 minutes."""
    phase = ((_seed(symbol) % 360) * math.pi) / 180.0
    swing = SWING * math.sin(2.0 * math.pi * now.timestamp() / PERIOD_SECONDS + phase)
    return round(round_to_tick(PROFILE, base_price(symbol) * (1.0 + swing)), 2)


class SimulatedMarketProvider:
    """Market provider with the same surface as MarketDataService."""

    def __init__(self, settings):
        self.settings = settings
        self.source = SOURCE

    def connection_info(self) -> Dict[str, Any]:
        return {"connected": True, "broker": SOURCE, "source": SOURCE, "account_ref": "SIMULATED",
                "simulated": True}

    def connection(self):
        return None

    def market_state(self) -> Dict[str, Any]:
        now = self.settings.now()
        state = session_state(PROFILE, now)
        state.update({
            "is_open": True,
            "status": "OPEN",
            "simulated": True,
            "session_close_utc": (now + timedelta(hours=8)).astimezone(timezone.utc)
            .isoformat().replace("+00:00", "Z"),
            "note": "Simulated market session for practice only. Not live NSE data.",
        })
        return state

    def fetch_candles(self, symbol: str, interval: str = "5minute",
                      lookback_days: int = 7) -> List[Dict[str, Any]]:
        symbol = str(symbol).upper()
        now = self.settings.now()
        price = live_price(symbol, now)
        phase = ((_seed(symbol) % 360) * math.pi) / 180.0
        count = 60
        last_bar = now.replace(second=0, microsecond=0)
        last_bar = last_bar - timedelta(minutes=last_bar.minute % 5)
        closes: List[float] = []
        for i in range(count - 1):
            progress = i / float(max(1, count - 2))
            trend = price * (0.960 + 0.032 * progress)
            wiggle = price * 0.006 * math.sin(i * 0.95 + phase)
            wiggle += price * 0.003 * math.cos(i * 1.9 + phase)
            closes.append(max(1.0, trend + wiggle))
        closes.append(price)
        bars: List[Dict[str, Any]] = []
        prev_close = closes[0]
        for i, close in enumerate(closes):
            t = last_bar - timedelta(minutes=5 * (count - 1 - i))
            open_ = prev_close if i else close * 0.998
            high = max(open_, close) + price * 0.0007
            low = min(open_, close) - price * 0.0007
            if i == count - 1:
                high = max(open_, close) + price * 0.0004
            volume = 190000.0 if i == count - 1 else 85000.0 + (i % 5) * 2500.0
            bars.append({
                "time": t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "open": round(open_, 4), "high": round(high, 4), "low": round(low, 4),
                "close": round(close, 4), "volume": volume,
            })
            prev_close = close
        return bars

    def fetch_quotes(self, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        now = self.settings.now()
        as_of = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        out: Dict[str, Dict[str, Any]] = {}
        for raw in symbols or []:
            symbol = str(raw).upper()
            out[symbol] = {
                "symbol": symbol,
                "price": live_price(symbol, now),
                "as_of": as_of,
                "fresh": True,
                "source": SOURCE,
                "timestamp_from_broker": False,
                "simulated": True,
            }
        return out


__all__ = ["SimulatedMarketProvider", "SOURCE", "live_price", "base_price"]
