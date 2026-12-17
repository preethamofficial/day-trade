"""Broker adapter interface. New brokers plug in by subclassing BrokerAdapter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.config.settings import Settings
from backend.errors import BrokerError


class BrokerAdapter(ABC):
    key: str = ""
    name: str = ""
    auth_type: str = "manual_token"  # manual_token or oauth_redirect
    docs_url: str = ""
    order_api_documented: bool = False

    def __init__(self, credentials: Dict[str, Any], settings: Settings,
                 transport: Optional[Callable[..., Tuple[int, str]]] = None,
                 now_fn: Optional[Callable[[], datetime]] = None):
        self.credentials = dict(credentials or {})
        self.settings = settings
        self.transport = transport
        self._now_fn = now_fn or settings.now

    def now(self) -> datetime:
        value = self._now_fn()
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @classmethod
    def api_status(cls, settings: Settings) -> Dict[str, Any]:
        return {
            "api_available": True,
            "reason": "Official broker API",
            "live_order_submission": "disabled_pending_compliance",
            "order_capable": False,
        }

    @abstractmethod
    def verify_credentials(self) -> Dict[str, Any]:
        """Call an authenticated endpoint and return a normalized profile."""

    @abstractmethod
    def fetch_profile(self) -> Dict[str, Any]:
        ...

    @abstractmethod
    def fetch_holdings(self) -> List[Dict[str, Any]]:
        ...

    @abstractmethod
    def fetch_positions(self) -> List[Dict[str, Any]]:
        ...

    @abstractmethod
    def fetch_margins(self) -> Dict[str, Any]:
        ...

    @abstractmethod
    def fetch_orders(self) -> List[Dict[str, Any]]:
        ...

    @abstractmethod
    def fetch_trades(self, order_id: Optional[str] = None) -> List[Dict[str, Any]]:
        ...

    @abstractmethod
    def fetch_quotes(self, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        """Return symbol -> {symbol, price, as_of (ISO UTC), source}."""

    @abstractmethod
    def fetch_candles(self, symbol: str, interval: str = "5minute",
                      lookback_days: int = 7) -> List[Dict[str, Any]]:
        """Return bars sorted oldest to newest with time, open, high, low, close, volume."""

    @abstractmethod
    def place_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        ...

    @abstractmethod
    def cancel_order(self, order_id: str) -> Dict[str, Any]:
        ...

    def logout(self) -> bool:
        """Best-effort remote token revocation. Returns True only if the broker confirms."""
        return False

    def _require_live(self) -> None:
        raise BrokerError(
            "Live order submission is disabled. The compliance review has not passed.",
            "LIVE_EXECUTION_DISABLED", 409,
        )


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: Any) -> Optional[datetime]:
    """Parse epoch seconds/milliseconds or ISO text to aware UTC."""
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.replace(".", "", 1).isdigit()):
            num = float(value)
            if num > 1e12:
                num = num / 1000.0
            return datetime.fromtimestamp(num, tz=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None
    if isinstance(value, str):
        text = value.strip()
        try:
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            dt = datetime.fromisoformat(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            for fmt in ("%d-%b-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                try:
                    return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
    return None


def first_value(data: Dict[str, Any], keys: Tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return default


def to_float(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def clean_symbol(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    for prefix in ("NSE:", "NSE-", "BSE:", "BSE-"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    if text.endswith("-EQ"):
        text = text[:-3]
    return text


def filter_market_hours(bars: List[Dict[str, Any]], intraday: bool = True) -> List[Dict[str, Any]]:
    """Keep NSE cash session bars only (09:15 to 15:30 IST, weekdays)."""
    if not intraday:
        return bars
    from zoneinfo import ZoneInfo

    ist = ZoneInfo("Asia/Kolkata")
    out = []
    for bar in bars:
        dt = parse_timestamp(bar.get("time"))
        if dt is None:
            continue
        local = dt.astimezone(ist)
        minutes = local.hour * 60 + local.minute
        if local.weekday() >= 5:
            continue
        if 9 * 60 + 15 <= minutes <= 15 * 60 + 30:
            out.append(bar)
    return out


def dedupe_sorted_bars(bars: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_time: Dict[str, Dict[str, Any]] = {}
    for bar in bars:
        if not bar.get("time"):
            continue
        by_time[str(bar["time"])] = bar
    return [by_time[k] for k in sorted(by_time.keys())]
