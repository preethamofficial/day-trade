"""Market profiles: timezone, session, currency, symbol rules and formatting.

One place for every market assumption so US, India, crypto and forex rules
never get mixed. Time handling uses the standard-library zoneinfo database, so
daylight-saving changes are correct for the IANA zone of each market.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, Optional, Tuple
from zoneinfo import ZoneInfo

SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,24}$")


@dataclass(frozen=True)
class MarketProfile:
    key: str
    name: str
    timezone: str
    currency: str
    currency_symbol: str
    open_time: Optional[str]          # local HH:MM, None for 24-hour markets
    close_time: Optional[str]
    trading_days: Tuple[int, ...]     # Python weekday numbers, Monday = 0
    has_opening_range: bool
    supports_sec: bool
    supports_pelosi: bool
    price_decimals: int
    tick_size: float
    lot_size: int
    provider_note: str
    holidays: Tuple[str, ...] = field(default_factory=tuple)
    typical_square_off: Optional[str] = None

    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


_PROFILES: Dict[str, MarketProfile] = {
    "us": MarketProfile(
        key="us",
        name="US equities",
        timezone="America/New_York",
        currency="USD",
        currency_symbol="$",
        open_time="09:30",
        close_time="16:00",
        trading_days=(0, 1, 2, 3, 4),
        has_opening_range=True,
        supports_sec=True,
        supports_pelosi=True,
        price_decimals=2,
        tick_size=0.01,
        lot_size=1,
        provider_note=(
            "Yahoo Finance chart data is free and unofficial; it can lag or "
            "rate-limit and is not exchange-grade real-time data."
        ),
        holidays=(
            "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03",
            "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
            "2026-11-26", "2026-12-25",
            "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26",
            "2027-05-31", "2027-06-18", "2027-07-05", "2027-09-06",
            "2027-11-25", "2027-12-24",
        ),
    ),
    "india": MarketProfile(
        key="india",
        name="India NSE equities and indices",
        timezone="Asia/Kolkata",
        currency="INR",
        currency_symbol="\u20b9",
        open_time="09:15",
        close_time="15:30",
        trading_days=(0, 1, 2, 3, 4),
        has_opening_range=True,
        supports_sec=False,
        supports_pelosi=False,
        price_decimals=2,
        tick_size=0.05,
        lot_size=1,
        provider_note=(
            "Yahoo NSE symbols (for example RELIANCE.NS, ^NSEI) are free and "
            "unofficial. NSE holiday dates are not bundled here: pass "
            "market_holidays in config or treat a closed-day result as closed. "
            "Broker intraday square-off time may be earlier than 15:30 IST; "
            "set flat_by to your broker's square-off time."
        ),
        typical_square_off="15:15",
    ),
    "crypto": MarketProfile(
        key="crypto",
        name="Crypto (24/7)",
        timezone="UTC",
        currency="USD",
        currency_symbol="$",
        open_time=None,
        close_time=None,
        trading_days=(0, 1, 2, 3, 4, 5, 6),
        has_opening_range=False,
        supports_sec=False,
        supports_pelosi=False,
        price_decimals=2,
        tick_size=0.01,
        lot_size=1,
        provider_note=(
            "Yahoo crypto pairs (BTC-USD, ETH-USD) are free and unofficial and "
            "are not exchange-grade order-book data. No opening-range rule."
        ),
    ),
    "forex": MarketProfile(
        key="forex",
        name="Forex (24 hours, Monday to Friday)",
        timezone="UTC",
        currency="USD",
        currency_symbol="$",
        open_time=None,
        close_time=None,
        trading_days=(0, 1, 2, 3, 4),
        has_opening_range=False,
        supports_sec=False,
        supports_pelosi=False,
        price_decimals=4,
        tick_size=0.0001,
        lot_size=1,
        provider_note=(
            "Yahoo forex pairs (EURUSD=X, USDINR=X) are indicative quotes, not "
            "executable prices. No opening-range rule. Times are UTC."
        ),
    ),
}

_ALIASES = {
    "us": "us", "usa": "us", "nyse": "us", "nasdaq": "us",
    "india": "india", "nse": "india", "bse": "india", "nifty": "india",
    "crypto": "crypto", "forex": "forex", "fx": "forex",
}

_INDIA_INDEXES = {"^NSEI", "^NSEBANK", "^CNXIT", "^CNXPHARMA", "^NSEMDCP50"}


def market_keys() -> Tuple[str, ...]:
    return tuple(_PROFILES.keys())


def get_profile(market: Optional[str] = "us") -> MarketProfile:
    key = (market or "us").strip().lower()
    key = _ALIASES.get(key, key)
    if key not in _PROFILES:
        raise ValueError(
            "unknown market %r: choose one of %s" % (market, ", ".join(market_keys()))
        )
    return _PROFILES[key]


def is_valid_symbol(symbol: str) -> bool:
    return bool(symbol and SYMBOL_RE.match(symbol.strip().upper()))


def detect_market(symbol: str) -> str:
    """Best-effort market from a ticker. Used only when no market is configured."""
    sym = (symbol or "").strip().upper()
    if sym.endswith((".NS", ".BO")) or sym in _INDIA_INDEXES:
        return "india"
    if sym.endswith(("=X", "=F")):
        return "forex"
    if sym.endswith(("-USD", "-USDT", "-EUR", "-INR", "-BTC", "-ETH")):
        return "crypto"
    return "us"


def normalize_symbol(symbol: str, market: Optional[str] = None) -> str:
    """Validate and uppercase a ticker without destroying exchange suffixes.

    NSE symbols keep the dot (RELIANCE.NS). US class shares keep their form
    here; the Yahoo mapping (to_provider_symbol) turns BRK.B into BRK-B.
    """
    if not isinstance(symbol, str):
        raise ValueError("symbol must be text")
    sym = symbol.strip().upper()
    if not is_valid_symbol(sym):
        raise ValueError(
            "invalid symbol %r: use letters, digits and . - = ^ only" % symbol
        )
    if market is not None:
        get_profile(market)  # validates the market name
    return sym


def to_provider_symbol(symbol: str, market: Optional[str] = None) -> str:
    """Ticker -> Yahoo Finance chart symbol.

    US: class dots become dashes (BRK.B -> BRK-B).
    India: dots are preserved (RELIANCE.NS stays RELIANCE.NS).
    Crypto/forex: already in Yahoo form (BTC-USD, USDINR=X).
    """
    sym = normalize_symbol(symbol, market)
    prof = get_profile(market or detect_market(sym))
    if prof.key == "us" and not sym.startswith("^"):
        return sym.replace(".", "-")
    return sym


def is_trading_day(profile: MarketProfile, day: date,
                   extra_holidays: Tuple[str, ...] = ()) -> bool:
    if day.weekday() not in profile.trading_days:
        return False
    iso = day.isoformat()
    return iso not in profile.holidays and iso not in tuple(extra_holidays)


def _hhmm_to_time(text: str) -> time:
    hh, mm = text.split(":")
    return time(int(hh), int(mm))


def session_bounds_local(profile: MarketProfile, day: date) -> Tuple[datetime, datetime]:
    """Local tz-aware open and close datetimes for a calendar day.

    24-hour profiles return 00:00 to 00:00 next day in the profile timezone.
    """
    tz = profile.tz()
    if profile.open_time is None or profile.close_time is None:
        start = datetime.combine(day, time(0, 0), tzinfo=tz)
        return start, start + timedelta(days=1)
    start = datetime.combine(day, _hhmm_to_time(profile.open_time), tzinfo=tz)
    end = datetime.combine(day, _hhmm_to_time(profile.close_time), tzinfo=tz)
    return start, end


def session_state(profile: MarketProfile, now_utc: datetime,
                  extra_holidays: Tuple[str, ...] = ()) -> dict:
    """Current market state from a UTC instant (aware, or naive meaning UTC)."""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)
    local = now_utc.astimezone(profile.tz())
    day = local.date()
    trading = is_trading_day(profile, day, extra_holidays)
    start, end = session_bounds_local(profile, day)
    open_now = False
    status = "CLOSED"
    note = ""
    if not trading:
        status = "CLOSED"
        note = "not a trading day for %s" % profile.name
    elif profile.open_time is None:
        open_now = True
        status = "OPEN"
        note = "24-hour session"
    elif start <= local < end:
        open_now = True
        status = "OPEN"
    elif local < start:
        status = "PRE_MARKET"
    else:
        status = "AFTER_HOURS"
    return {
        "market": profile.key,
        "name": profile.name,
        "status": status,
        "is_open": open_now,
        "is_trading_day": trading,
        "local_time": local.isoformat(timespec="seconds"),
        "timezone": profile.timezone,
        "session_open_utc": start.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "session_close_utc": end.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "currency": profile.currency,
        "note": note,
    }


def parse_hhmm(text: str) -> Tuple[int, int]:
    if not isinstance(text, str) or not re.match(r"^\d{2}:\d{2}$", text.strip()):
        raise ValueError("time must be HH:MM, got %r" % (text,))
    hh, mm = (int(x) for x in text.strip().split(":"))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError("time out of range: %r" % (text,))
    return hh, mm


def local_time_on(profile: MarketProfile, day: date, hhmm: str) -> datetime:
    """Tz-aware local datetime for a market time on a date (DST-correct)."""
    hh, mm = parse_hhmm(hhmm)
    return datetime.combine(day, time(hh, mm), tzinfo=profile.tz())


def round_to_tick(profile: MarketProfile, price: float) -> float:
    if profile.tick_size <= 0:
        raise ValueError("profile tick_size must be positive")
    ticks = round(float(price) / profile.tick_size)
    decimals = max(profile.price_decimals, 4)
    return round(ticks * profile.tick_size, decimals)


def format_price(profile: MarketProfile, price: float) -> str:
    if price is None:
        return "n/a"
    return "%s%s" % (profile.currency_symbol, format(float(price), ",.%df" % profile.price_decimals))


def format_money(profile: MarketProfile, amount: float) -> str:
    return format_price(profile, amount)


def quote_provenance(profile: MarketProfile, source: str, data_time_utc: Optional[datetime],
                     now_utc: datetime, max_age_seconds: int = 900,
                     retrieval_time_utc: Optional[datetime] = None) -> dict:
    """Describe a quote's source, time, age and freshness. Never hides staleness."""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    age = None
    fresh = False
    if data_time_utc is not None:
        if data_time_utc.tzinfo is None:
            data_time_utc = data_time_utc.replace(tzinfo=timezone.utc)
        age = int((now_utc - data_time_utc).total_seconds())
        fresh = 0 <= age <= max_age_seconds
    return {
        "provider": source,
        "symbol_market": profile.key,
        "exchange_or_market": profile.name,
        "data_time": data_time_utc.astimezone(timezone.utc).isoformat(timespec="seconds") if data_time_utc else None,
        "retrieval_time": (retrieval_time_utc or now_utc).astimezone(timezone.utc).isoformat(timespec="seconds"),
        "timezone": profile.timezone,
        "currency": profile.currency,
        "age_seconds": age,
        "max_age_seconds": max_age_seconds,
        "fresh": fresh,
        "status": "FRESH" if fresh else ("DATA_STALE" if age is not None else "DATA_UNAVAILABLE"),
        "warning": profile.provider_note,
    }
