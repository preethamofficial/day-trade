"""Offline test helpers for the web platform. No live broker calls."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from backend.config.settings import Settings
from backend.database.db import Database
from backend.errors import BrokerError

IST = ZoneInfo("Asia/Kolkata")


def iso_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def ist_dt(day: datetime, hhmm: str = "10:30") -> datetime:
    hh, mm = (int(x) for x in hhmm.split(":"))
    return day.replace(hour=hh, minute=mm, second=0, microsecond=0, tzinfo=IST)


def prev_weekday(day) -> Any:
    d = day - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def next_weekday(day) -> Any:
    d = day + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _session_times(day) -> List[datetime]:
    cur = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST)
    end = datetime(day.year, day.month, day.day, 15, 25, tzinfo=IST)
    out = []
    while cur <= end:
        out.append(cur)
        cur += timedelta(minutes=5)
    return out


def make_quotes(symbols: List[str], price_fn, now_utc: datetime,
                fresh: bool = True, age_seconds: int = 0) -> Dict[str, Dict[str, Any]]:
    as_of = now_utc - timedelta(seconds=age_seconds)
    out = {}
    for sym in symbols:
        out[sym] = {
            "symbol": sym, "price": round(float(price_fn(sym)), 2), "as_of": iso_utc(as_of),
            "fresh": fresh, "source": "fake_broker", "timestamp_from_broker": False,
        }
    return out


class FakeMarketProvider:
    """Deterministic market data provider with the same surface as MarketDataService."""

    def __init__(self, bars_by_symbol: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                 clock=None, connected: bool = True, source: str = "fake_broker",
                 market_open: Optional[bool] = None, quote_overrides: Optional[Dict[str, Any]] = None,
                 stale_symbols: Optional[List[str]] = None, fail_symbols: Optional[List[str]] = None):
        self.bars_by_symbol = bars_by_symbol or {}
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.connected = connected
        self.source = source
        self.market_open_override = market_open
        self.quote_overrides = quote_overrides or {}
        self.stale_symbols = set(stale_symbols or [])
        self.fail_symbols = set(fail_symbols or [])

    def connection_info(self):
        return {"connected": self.connected, "broker": self.source if self.connected else None,
                "source": self.source if self.connected else "none"}

    def connection(self):
        return None

    def market_state(self):
        from trader_core.markets import get_profile, session_state
        state = session_state(get_profile("india"), self.clock())
        if self.market_open_override is not None:
            state["is_open"] = bool(self.market_open_override)
            state["status"] = "OPEN" if self.market_open_override else "CLOSED"
        return state

    def fetch_candles(self, symbol: str, interval: str = "5minute", lookback_days: int = 7):
        if not self.connected:
            raise BrokerError("Broker is not connected.", "BROKER_NOT_CONNECTED", 409)
        if symbol in self.fail_symbols:
            raise BrokerError("Simulated market data failure for %s." % symbol, "BROKER_NETWORK")
        bars = self.bars_by_symbol.get(symbol)
        if bars is None:
            raise BrokerError("No fixture candles for %s." % symbol, "DATA_UNAVAILABLE")
        return [dict(b) for b in bars]

    def _last_close(self, symbol: str) -> float:
        bars = self.bars_by_symbol.get(symbol) or []
        return float(bars[-1]["close"]) if bars else 100.0

    def fetch_quotes(self, symbols: List[str]):
        now = self.clock()
        out = {}
        for sym in symbols:
            override = self.quote_overrides.get(sym)
            if override is not None:
                if isinstance(override, Exception):
                    raise override
                out[sym] = dict(override)
                continue
            price = self._last_close(sym)
            age = 3600 if sym in self.stale_symbols else 0
            out[sym] = {
                "symbol": sym, "price": round(price, 2),
                "as_of": iso_utc(now - timedelta(seconds=age)),
                "age_seconds": age, "fresh": sym not in self.stale_symbols,
                "source": self.source, "timestamp_from_broker": False,
            }
        return out


def make_bars(now_ist: datetime, start_price: float = 100.0, slope: float = 0.085,
              amplitude: float = 0.55, base_volume: float = 90000.0,
              last_volume: float = 180000.0, pattern: str = "breakout",
              bars_count: Optional[int] = None) -> List[Dict[str, Any]]:
    """Build 5-minute NSE bars ending near now_ist that form a breakout setup."""
    day = now_ist.date()
    prev = prev_weekday(day)
    times = _session_times(prev)
    # Today's completed bars, up to the last 5-minute boundary before now.
    cur = datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST)
    last_start = now_ist.replace(second=0, microsecond=0)
    last_start = last_start - timedelta(minutes=last_start.minute % 5)
    while cur < last_start and cur <= datetime(day.year, day.month, day.day, 15, 25, tzinfo=IST):
        times.append(cur)
        cur += timedelta(minutes=5)
    if now_ist.hour * 60 + now_ist.minute < 9 * 60 + 20:
        times = _session_times(prev)
    if bars_count is not None:
        times = times[-int(bars_count):]
    closes: List[float] = []
    sign = 1.0 if pattern != "declining" else -1.0
    for i in range(len(times)):
        if pattern == "declining":
            value = start_price - i * 0.06 + math.sin(i * 0.6) * 0.25
        else:
            value = start_price + i * slope + math.sin(i * 0.7) * amplitude
        closes.append(max(1.0, value))
    if pattern == "breakout" and len(closes) >= 6:
        # Force a clean rising finish and a new 20-bar high on the latest bar.
        top = max(closes[-21:-1])
        base = top - 0.95
        for j in range(5):
            closes[-5 + j] = base + j * 0.16
        closes[-1] = top + 0.25
    bars: List[Dict[str, Any]] = []
    prev_close = closes[0]
    for i, (t, close) in enumerate(zip(times, closes)):
        open_ = prev_close
        high = max(open_, close) + 0.12 + (0.05 if i % 3 == 0 else 0.0)
        low = min(open_, close) - 0.12
        volume = last_volume if i == len(times) - 1 else base_volume
        bars.append({"time": iso_utc(t.astimezone(timezone.utc)), "open": round(open_, 4),
                     "high": round(high, 4), "low": round(low, 4), "close": round(close, 4),
                     "volume": volume})
        prev_close = close
    return bars


def make_settings(tmp: Path, now_ref: List[datetime], **overrides) -> Settings:
    kwargs = {
        "data_dir": tmp,
        "rate_limit_enabled": False,
        "universe_scan_limit": 3,
        "now_fn": lambda: now_ref[0],
    }
    kwargs.update(overrides)
    return Settings.from_env(**kwargs)


def make_app(tmp: Path, now_ref: List[datetime], provider: FakeMarketProvider, **overrides):
    from backend.app import create_app
    settings = make_settings(tmp, now_ref, **overrides)
    db = Database(settings.effective_database_url)
    app = create_app(settings=settings, database=db,
                     market_factory=lambda _db, _uid, _settings, _pref=None: provider)
    return app, settings, db


def register(client, email: str = "trader@example.com", name: str = "Test Trader",
             password: str = "StrongPass123!") -> Dict[str, str]:
    r = client.post("/api/auth/register", json={"email": email, "name": name, "password": password})
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": r.json()["csrf_token"]}


def login(client, email: str = "trader@example.com", password: str = "StrongPass123!") -> Dict[str, str]:
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"X-CSRF-Token": r.json()["csrf_token"]}


def seed_connected_broker(db, settings, user_id: int, broker: str = "groww",
                          now_utc: Optional[datetime] = None, expires_in_hours: float = 12.0):
    """Insert a verified, encrypted broker connection for offline workflow tests."""
    from datetime import timedelta
    from sqlalchemy import select
    from backend.brokers.registry import encrypt_for_storage
    from backend.database.db import to_naive_utc
    from backend.database.models import BrokerConnection
    now = now_utc or settings.now()
    if broker == "groww":
        creds = {"access_token": "offline-test-groww-token"}
        ref, name = "GROWW-TEST", "Offline Groww"
    else:
        creds = {"auth_token": "offline-test-angel-token", "feed_token": "offline-feed",
                 "client_code": "ANGEL-TEST"}
        ref, name = "ANGEL-TEST", "Offline Angel One"
    with db.session() as s:
        row = s.scalar(select(BrokerConnection).where(
            BrokerConnection.user_id == user_id, BrokerConnection.broker == broker))
        if row is None:
            row = BrokerConnection(user_id=user_id, broker=broker)
            s.add(row)
        row.status = "connected"
        row.account_ref = ref
        row.display_name = name
        row.encrypted_token = encrypt_for_storage(settings, creds)
        row.token_issued_at = to_naive_utc(now)
        row.token_expires_at = to_naive_utc(now + timedelta(hours=expires_in_hours))
        row.last_verified_at = to_naive_utc(now)
        row.last_sync_at = to_naive_utc(now)
        row.last_error = None
        row.api_status = "connected"
        row.meta_json = {"auth_flow": "manual_token"} if broker == "groww" else {
            "auth_flow": "oauth_redirect", "client_code": "ANGEL-TEST"}


def scan_ready_provider(now_ref: List[datetime], symbols=("RELIANCE", "TCS", "HDFCBANK"),
                        **kwargs) -> FakeMarketProvider:
    now_ist = now_ref[0].astimezone(IST)
    bars = {}
    anchors = {"RELIANCE": 100.0, "TCS": 180.0, "HDFCBANK": 90.0}
    for i, sym in enumerate(symbols):
        bars[sym] = make_bars(now_ist, start_price=anchors.get(sym, 100.0 + i * 20),
                              pattern=kwargs.get("pattern", "breakout"))
    return FakeMarketProvider(
        bars_by_symbol=bars, clock=lambda: now_ref[0], source="fake_broker",
        market_open=kwargs.get("market_open"), stale_symbols=kwargs.get("stale_symbols"),
        fail_symbols=kwargs.get("fail_symbols"), quote_overrides=kwargs.get("quote_overrides"),
    )
