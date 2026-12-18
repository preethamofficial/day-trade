"""Market data access through the connected broker's official API."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.orm import Session

from trader_core.markets import get_profile, session_state

from backend.brokers import registry
from backend.brokers.base import parse_timestamp
from backend.brokers.service import selected_connection
from backend.config.settings import Settings
from backend.errors import AppError, BrokerError, EngineError
from backend.portfolio.service import get_preference


class MarketDataService:
    def __init__(self, db: Session, user_id: int, settings: Settings, pref=None,
                 adapter_factory: Optional[Callable[..., Any]] = None):
        self.db = db
        self.user_id = user_id
        self.settings = settings
        self.pref = pref or get_preference(db, user_id)
        self._adapter_factory = adapter_factory
        self._adapter_instance = None
        self._connection = None

    def connection(self):
        if self._connection is None:
            self._connection = selected_connection(self.db, self.user_id, self.pref.selected_broker)
        return self._connection

    @property
    def source(self) -> str:
        conn = self.connection()
        return conn.broker if conn else "none"

    def connection_info(self) -> Dict[str, Any]:
        conn = self.connection()
        if conn is None:
            return {"connected": False, "broker": None, "source": "none"}
        return {"connected": True, "broker": conn.broker, "source": conn.broker,
                "account_ref": conn.account_ref}

    def _adapter(self):
        if self._adapter_instance is None:
            conn = self.connection()
            if conn is None:
                raise EngineError("Connect a broker account to load market data.",
                                  "BROKER_NOT_CONNECTED", 409)
            if self._adapter_factory is not None:
                self._adapter_instance = self._adapter_factory(conn, self.settings)
            else:
                self._adapter_instance = registry.build_adapter(conn, self.settings)
        return self._adapter_instance

    def market_state(self) -> Dict[str, Any]:
        profile = get_profile("india")
        state = session_state(profile, self.settings.now())
        state["holidays_configured"] = False
        return state

    def fetch_candles(self, symbol: str, interval: str = "5minute",
                      lookback_days: int = 7) -> List[Dict[str, Any]]:
        adapter = self._adapter()
        bars = adapter.fetch_candles(symbol, interval, lookback_days)
        if not isinstance(bars, list):
            raise BrokerError("Market data provider returned an invalid candle list.",
                              "BROKER_INVALID_RESPONSE")
        return bars

    def fetch_quotes(self, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        adapter = self._adapter()
        raw = adapter.fetch_quotes(symbols)
        now = self.settings.now()
        out: Dict[str, Dict[str, Any]] = {}
        for sym, quote in (raw or {}).items():
            if not isinstance(quote, dict):
                continue
            price = quote.get("price")
            if price is None or float(price) <= 0:
                continue
            as_of = parse_timestamp(quote.get("as_of"))
            age = None
            fresh = False
            if as_of is not None:
                age = (now - as_of).total_seconds()
                fresh = -5.0 <= age <= float(self.settings.max_quote_age_seconds)
            out[str(sym).upper()] = {
                "symbol": str(sym).upper(),
                "price": float(price),
                "as_of": as_of.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if as_of else None,
                "age_seconds": round(age, 2) if age is not None else None,
                "fresh": fresh,
                "source": quote.get("source") or self.source,
                "timestamp_from_broker": bool(quote.get("timestamp_from_broker")),
            }
        return out


def get_market_provider(db: Session, user_id: int, settings: Settings, pref=None,
                        factory: Optional[Callable[..., Any]] = None):
    pref = pref or get_preference(db, user_id)
    config = pref.config_json if isinstance(pref.config_json, dict) else {}
    if config.get("simulation_mode") is True:
        from backend.market_data.simulator import SimulatedMarketProvider
        return SimulatedMarketProvider(settings)
    if factory is not None:
        return factory(db, user_id, settings, pref)
    return MarketDataService(db, user_id, settings, pref)


def provider_is_connected(provider) -> bool:
    try:
        info = provider.connection_info()
        return bool(info.get("connected"))
    except Exception:
        return False
