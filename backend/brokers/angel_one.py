"""Angel One SmartAPI adapter.

Docs checked 2026-12-17:
  - Official login: SmartAPI publisher login redirect returns auth_token and
    feed_token to the registered redirect URL. The app never asks for or stores
    the client's PIN, password or TOTP.
  - API key: one app-level SmartAPI key from the environment.
  - From 1 April 2026, Angel One accepts API orders only from the registered
    static IP. The platform records whether that registration is confirmed and
    keeps live order submission disabled pending compliance review.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from backend.config.settings import Settings
from backend.errors import BrokerError
from .base import (
    BrokerAdapter, clean_symbol, dedupe_sorted_bars, filter_market_hours, first_value, iso,
    parse_timestamp, to_float,
)

IST = ZoneInfo("Asia/Kolkata")
_BASE_PATH = "/rest/secure/angelbroking"
_LOGIN_PATH = "/rest/auth/angelbroking/user/v1/loginByPassword"


class AngelOneAdapter(BrokerAdapter):
    key = "angel_one"
    name = "Angel One"
    auth_type = "oauth_redirect"
    docs_url = "https://smartapi.angelone.in/docs"
    order_api_documented = True

    def __init__(self, credentials: Dict[str, Any], settings: Settings,
                 transport: Optional[Callable[..., Tuple[int, str]]] = None,
                 now_fn: Optional[Callable[[], datetime]] = None,
                 allow_live_orders: bool = False,
                 instrument_master: Optional[List[Dict[str, Any]]] = None):
        super().__init__(credentials, settings, transport, now_fn)
        self._auth_token = str(self.credentials.get("auth_token") or "").strip()
        self._feed_token = str(self.credentials.get("feed_token") or "").strip()
        self.client_code = str(
            self.credentials.get("client_code") or self.credentials.get("clientcode") or ""
        ).strip()
        self.api_key = str(self.settings.angel_one_api_key or "").strip()
        self.allow_live_orders = bool(allow_live_orders)
        self._instrument_master = instrument_master
        self._client_ip = str(self.credentials.get("client_ip") or "127.0.0.1")
        self._public_ip = str(self.credentials.get("public_ip") or self._client_ip)
        self._mac = str(self.credentials.get("mac_address") or "00:00:00:00:00:00")
        if not self._auth_token:
            raise BrokerError("Angel One session token is missing. Connect Angel One again.",
                              "BROKER_AUTH_REQUIRED", 401)

    def __repr__(self) -> str:
        return "AngelOneAdapter(base_url=%r, live=%r)" % (self.settings.angel_one_base_url, self.allow_live_orders)

    @classmethod
    def api_status(cls, settings: Settings) -> Dict[str, Any]:
        available = bool(settings.angel_one_api_key)
        return {
            "api_available": available,
            "reason": (
                "Official Angel One SmartAPI. Publisher login redirect is configured."
                if available else
                "Server has no ANGEL_ONE_API_KEY. Add the SmartAPI app key to the server environment."
            ),
            "live_order_submission": "disabled_pending_verification",
            "order_capable": False,
            "auth_flow": "oauth_redirect",
            "token_expiry": "Midnight IST, or until logout",
            "docs_url": cls.docs_url,
            "static_ip_required": True,
            "static_ip_registered": bool(settings.angel_one_static_ip_registered),
            "static_ip_note": (
                "Since 1 April 2026 Angel One accepts API orders only from a registered static IP."
            ),
        }

    @classmethod
    def build_authorize_url(cls, settings: Settings, state: str,
                            redirect_uri: Optional[str] = None) -> str:
        if not settings.angel_one_api_key:
            raise BrokerError(
                "Angel One is not configured on this server. Set ANGEL_ONE_API_KEY.",
                "BROKER_NOT_CONFIGURED", 409,
            )
        target = redirect_uri or settings.angel_one_redirect_uri
        if not target:
            raise BrokerError("ANGEL_ONE_REDIRECT_URI is not configured.", "BROKER_NOT_CONFIGURED", 409)
        query = urllib.parse.urlencode({
            "api_key": settings.angel_one_api_key,
            "redirect_url": target,
            "state": state,
        })
        return settings.angel_one_login_base + "?" + query

    def token_expiry(self) -> datetime:
        now_ist = self.now().astimezone(IST)
        expiry = now_ist.replace(hour=23, minute=59, second=59, microsecond=0)
        if now_ist >= expiry:
            expiry = expiry + timedelta(days=1)
        return expiry.astimezone(timezone.utc)

    def _headers(self) -> Dict[str, str]:
        if not self.api_key:
            raise BrokerError("Server has no ANGEL_ONE_API_KEY.", "BROKER_NOT_CONFIGURED", 409)
        return {
            "Authorization": "Bearer " + self._auth_token,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": self._client_ip,
            "X-ClientPublicIP": self._public_ip,
            "X-MACAddress": self._mac,
            "X-PrivateKey": self.api_key,
        }

    @staticmethod
    def _default_transport(method: str, url: str, headers: Dict[str, str], body: Optional[str],
                           timeout: int = 15) -> Tuple[int, str]:
        data = body.encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            try:
                text = exc.read().decode("utf-8", "replace")
            except Exception:
                text = ""
            return exc.code, text
        except urllib.error.URLError as exc:
            raise BrokerError("Network error contacting Angel One: %s" % exc.reason, "BROKER_NETWORK")

    def _call(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Any:
        url = self.settings.angel_one_base_url.rstrip("/") + path
        headers = self._headers()
        payload = json.dumps(body) if body is not None else None
        transport = self.transport or self._default_transport
        try:
            status, text = transport(method, url, headers, payload, 15)
        except BrokerError:
            raise
        except Exception:
            raise BrokerError("Network error contacting Angel One.", "BROKER_NETWORK")
        try:
            doc = json.loads(text) if text else {}
        except ValueError:
            raise BrokerError("Angel One returned an unreadable response.", "BROKER_INVALID_RESPONSE")
        if status in (401, 403):
            raise BrokerError("Angel One rejected the session token. Connect Angel One again.",
                              "BROKER_TOKEN_EXPIRED", 401)
        if status == 429:
            raise BrokerError("Angel One rate limit reached.", "BROKER_RATE_LIMIT", 429)
        if status >= 500:
            raise BrokerError("Angel One server error (HTTP %d)." % status, "BROKER_UNAVAILABLE", status)
        if status >= 400:
            msg = doc.get("message") if isinstance(doc, dict) else ""
            raise BrokerError("Angel One request failed (HTTP %d): %s" % (status, msg or "error"),
                              "BROKER_ERROR", status)
        if not isinstance(doc, dict):
            raise BrokerError("Angel One returned an invalid response.", "BROKER_INVALID_RESPONSE")
        if doc.get("status") is False:
            msg = str(doc.get("message") or doc.get("errorcode") or "request failed")
            code = str(doc.get("errorcode") or "")
            if code in ("AG8001", "AG8002", "AG8003"):
                raise BrokerError("Angel One session expired: %s" % msg, "BROKER_TOKEN_EXPIRED", 401)
            raise BrokerError("Angel One error: %s" % msg, "BROKER_ERROR")
        return doc.get("data")

    # ---- profile and account

    def fetch_profile(self) -> Dict[str, Any]:
        data = self._call("GET", _BASE_PATH + "/user/v1/getProfile")
        if not isinstance(data, dict):
            raise BrokerError("Angel One profile response was empty.", "BROKER_INVALID_RESPONSE")
        ref = first_value(data, ("clientcode", "client_code", "clientCode", "userid"))
        if not self.client_code and ref:
            self.client_code = str(ref)
        name = first_value(data, ("name", "username"))
        return {
            "broker": "angel_one",
            "account_ref": str(ref) if ref is not None else (self.client_code or None),
            "display_name": str(name) if name else "Angel One account",
            "email": first_value(data, ("email",)),
            "mobile": first_value(data, ("mobilenumber", "mobile")),
            "exchanges": first_value(data, ("exchanges",), []),
            "raw": data,
        }

    def verify_credentials(self) -> Dict[str, Any]:
        return self.fetch_profile()

    @staticmethod
    def _rows(data: Any) -> List[Dict[str, Any]]:
        if isinstance(data, list):
            return [r for r in data if isinstance(r, dict)]
        if isinstance(data, dict):
            for key in ("holdings", "positions", "orders", "trades", "data"):
                if isinstance(data.get(key), list):
                    return [r for r in data[key] if isinstance(r, dict)]
        return []

    def fetch_holdings(self) -> List[Dict[str, Any]]:
        return self._rows(self._call("GET", _BASE_PATH + "/portfolio/v1/getHolding"))

    def fetch_positions(self) -> List[Dict[str, Any]]:
        return self._rows(self._call("GET", _BASE_PATH + "/order/v1/getPosition"))

    def fetch_margins(self) -> Dict[str, Any]:
        data = self._call("GET", _BASE_PATH + "/user/v1/getRMS")
        return data if isinstance(data, dict) else {"value": data}

    def fetch_orders(self) -> List[Dict[str, Any]]:
        return self._rows(self._call("GET", _BASE_PATH + "/order/v1/getOrderBook"))

    def fetch_trades(self, order_id: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self._rows(self._call("GET", _BASE_PATH + "/order/v1/getTradeBook"))
        if order_id:
            rows = [r for r in rows if str(first_value(r, ("orderid", "order_id"), "")) == str(order_id)]
        return rows

    # ---- instrument master and market data

    def _load_instrument_master(self) -> List[Dict[str, Any]]:
        if self._instrument_master is not None:
            return self._instrument_master
        cache = Path(self.settings.data_dir) / "angel_instruments.json"
        if cache.exists():
            age = time.time() - cache.stat().st_mtime
            if 0 <= age < 24 * 3600:
                try:
                    rows = json.loads(cache.read_text(encoding="utf-8"))
                    if isinstance(rows, list) and rows:
                        self._instrument_master = rows
                        return rows
                except (OSError, ValueError):
                    pass
        req = urllib.request.Request(
            self.settings.angel_one_instrument_master_url,
            headers={"Accept": "application/json", "User-Agent": "day-trader-platform/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read().decode("utf-8", "replace")
            rows = json.loads(raw)
        except Exception:
            raise BrokerError("Angel One instrument master is unavailable.", "BROKER_NETWORK")
        if not isinstance(rows, list):
            raise BrokerError("Angel One instrument master is invalid.", "BROKER_INVALID_RESPONSE")
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows), encoding="utf-8")
            tmp.replace(cache)
        except OSError:
            pass
        self._instrument_master = rows
        return rows

    def resolve_symbol(self, symbol: str) -> Tuple[str, str]:
        clean = clean_symbol(symbol)
        rows = self._load_instrument_master()
        eq = clean + "-EQ"
        fallback = None
        for row in rows:
            if not isinstance(row, dict) or str(row.get("exch_seg", "")).upper() != "NSE":
                continue
            sym = str(row.get("symbol") or "").upper()
            if sym == eq:
                token = str(row.get("token") or "").strip()
                if token:
                    return token, sym
            elif sym == clean and fallback is None:
                token = str(row.get("token") or "").strip()
                if token:
                    fallback = (token, sym)
        if fallback:
            return fallback
        raise BrokerError("Symbol %s was not found in the Angel One NSE instrument master." % clean,
                          "BROKER_SYMBOL_NOT_FOUND", 404)

    def fetch_quotes(self, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        fetched = self.now()
        for raw_symbol in symbols:
            sym = clean_symbol(raw_symbol)
            if not sym:
                continue
            token, trading_symbol = self.resolve_symbol(sym)
            data = self._call("POST", _BASE_PATH + "/order/v1/getLtpData", {
                "exchange": "NSE", "trading_symbol": trading_symbol, "symboltoken": token,
            })
            if not isinstance(data, dict):
                continue
            price = to_float(first_value(data, ("ltp", "last_price", "lastPrice")))
            if price is None or price <= 0:
                continue
            ts = parse_timestamp(first_value(data, (
                "exchange_timestamp", "exchangeTimestamp", "last_trade_time", "timestamp")))
            out[sym] = {
                "symbol": sym, "price": price, "as_of": iso(ts or fetched),
                "source": "angel_one", "timestamp_from_broker": ts is not None,
            }
        if not out:
            raise BrokerError("Angel One returned no usable live prices.", "BROKER_INVALID_RESPONSE")
        return out

    def fetch_candles(self, symbol: str, interval: str = "5minute",
                      lookback_days: int = 7) -> List[Dict[str, Any]]:
        sym = clean_symbol(symbol)
        token, _trading_symbol = self.resolve_symbol(sym)
        interval_map = {
            "1minute": "ONE_MINUTE", "5minute": "FIVE_MINUTE", "15minute": "FIFTEEN_MINUTE",
            "1hour": "ONE_HOUR", "1day": "ONE_DAY",
        }
        api_interval = interval_map.get(interval, "FIVE_MINUTE")
        now_ist = self.now().astimezone(IST)
        start = now_ist - timedelta(days=max(1, int(lookback_days)))
        data = self._call("POST", _BASE_PATH + "/historical/v1/getCandleData", {
            "exchange": "NSE", "symboltoken": token, "interval": api_interval,
            "fromdate": start.strftime("%Y-%m-%d %H:%M"),
            "todate": now_ist.strftime("%Y-%m-%d %H:%M"),
        })
        rows = data if isinstance(data, list) else []
        bars: List[Dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                continue
            ts = parse_timestamp(row[0])
            o, h, l, c, v = (to_float(row[1]), to_float(row[2]), to_float(row[3]),
                             to_float(row[4]), to_float(row[5]) or 0.0)
            if ts is None or None in (o, h, l, c) or c <= 0 or h < l:
                continue
            bars.append({"time": iso(ts), "open": o, "high": h, "low": l, "close": c, "volume": v})
        bars = dedupe_sorted_bars(filter_market_hours(bars, intraday=(interval != "1day")))
        if not bars:
            raise BrokerError("Angel One returned no complete candles for %s." % sym, "DATA_UNAVAILABLE")
        return bars

    # ---- orders (disabled by default)

    def place_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.allow_live_orders or not self.settings.live_orders_allowed:
            self._require_live()
        if not self.settings.angel_one_static_ip_registered:
            raise BrokerError(
                "Angel One API orders need a registered static IP. Confirm the registration first.",
                "STATIC_IP_NOT_REGISTERED", 409,
            )
        sym = clean_symbol(payload.get("symbol"))
        token, trading_symbol = self.resolve_symbol(sym)
        order_type = str(payload.get("order_type") or "LIMIT").upper()
        price = float(payload.get("price") or 0)
        body: Dict[str, Any] = {
            "variety": "NORMAL",
            "tradingsymbol": trading_symbol,
            "symboltoken": token,
            "transactiontype": str(payload.get("side") or "BUY").upper(),
            "exchange": "NSE",
            "ordertype": "MARKET" if order_type == "MARKET" else "LIMIT",
            "producttype": "INTRADAY",
            "duration": "DAY",
            "price": "0" if order_type == "MARKET" else str(round(price, 2)),
            "squareoff": "0",
            "stoploss": "0",
            "quantity": str(int(payload.get("qty") or payload.get("quantity") or 0)),
        }
        if payload.get("order_ref"):
            # Angel One uses a separate unique order id parameter only if provided.
            body["uniqueorderid"] = str(payload.get("order_ref"))[:20]
        data = self._call("POST", _BASE_PATH + "/order/v1/placeOrder", body)
        oid = first_value(data, ("orderid", "order_id"), None) if isinstance(data, dict) else None
        return {"broker_order_id": str(oid) if oid is not None else None,
                "raw": data if isinstance(data, dict) else {}}

    def cancel_order(self, order_id: str) -> Dict[str, Any]:
        if not self.allow_live_orders or not self.settings.live_orders_allowed:
            self._require_live()
        if not order_id:
            raise BrokerError("Invalid order id.", "BROKER_INVALID_REQUEST", 422)
        data = self._call("POST", _BASE_PATH + "/order/v1/cancelOrder", {
            "variety": "NORMAL", "orderid": str(order_id),
        })
        return {"broker_order_id": str(order_id), "raw": data if isinstance(data, dict) else {}}

    def logout(self) -> bool:
        try:
            self._call("POST", _BASE_PATH + "/user/v1/logout", {})
            return True
        except BrokerError:
            return False
