"""Groww Trading API: read-only client and order preview. No live orders.

Checked against https://groww.in/trade-api/docs on 2026-12-16:
  base URL https://api.groww.in, headers Authorization: Bearer <token>,
  Accept: application/json, X-API-VERSION: 1.0. Access tokens expire daily
  at 06:00. Read-only endpoints are limited to GET requests. Order create,
  modify and cancel are state-changing and are NOT implemented here.

Safety:
  - this client refuses every method except GET
  - every path must match the read-only allowlist
  - tokens are read from GROWW_ACCESS_TOKEN, never logged or stored
  - build_order_preview() returns a payload + warnings and never calls HTTP
  - place_order() always raises: live execution is disabled by design
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from .workspace import redact_secrets, utc_now

BASE_URL = "https://api.groww.in"
API_VERSION = "1.0"
TOKEN_ENV = "GROWW_ACCESS_TOKEN"
DOCS_URL = "https://groww.in/trade-api/docs"
DOCS_CHECKED = "2026-12-16"

READ_ONLY_PATHS = (
    "/v1/user/detail",
    "/v1/holdings/user",
    "/v1/positions/user",
    "/v1/margins/detail/user",
    "/v1/order/list",
    "/v1/order/status/",
    "/v1/order/detail/",
    "/v1/order/trades/",
    "/v1/live-data/quote",
    "/v1/live-data/ltp",
    "/v1/live-data/ohlc",
    "/v1/historical/candles",
)

EXCHANGES = ("NSE", "BSE")
SEGMENTS = ("CASH", "FNO")
PRODUCTS = ("CNC", "MIS", "NRML")
ORDER_TYPES = ("LIMIT", "MARKET", "SL", "SL-M")
TRANSACTION_TYPES = ("BUY", "SELL")
VALIDITIES = ("DAY", "IOC")

_REF_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9&\-_.]{1,32}$")


class GrowwError(Exception):
    def __init__(self, message: str, code: str = "GROWW_ERROR", status: Optional[int] = None):
        super().__init__(message)
        self.code = code
        self.status = status


class GrowwAuthError(GrowwError):
    def __init__(self, message: str):
        super().__init__(message, "GROWW_AUTH_ERROR", 401)


class GrowwBlockedError(GrowwError):
    def __init__(self, message: str):
        super().__init__(message, "GROWW_BLOCKED", None)


def _urllib_transport(method: str, url: str, headers: Dict[str, str], timeout: int) -> Tuple[int, str]:
    req = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            pass
        return exc.code, body
    except urllib.error.URLError as exc:
        raise GrowwError("network error contacting Groww: %s" % exc.reason, "GROWW_NETWORK")


class GrowwReadOnlyClient:
    """GET-only client for the documented read-only Groww endpoints."""

    MODE = "READ_ONLY"

    def __init__(self, access_token: Optional[str] = None,
                 transport: Optional[Callable[..., Tuple[int, str]]] = None,
                 base_url: str = BASE_URL, timeout: int = 15,
                 env: Optional[Dict[str, str]] = None):
        token = access_token if access_token is not None else (env or os.environ).get(TOKEN_ENV)
        token = (token or "").strip()
        if not token:
            raise GrowwAuthError(
                "no Groww access token: set %s in your local environment. "
                "The token expires daily at 06:00 IST; generate a new one from Groww." % TOKEN_ENV
            )
        self._token = token
        self._transport = transport or _urllib_transport
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.last_success: Optional[str] = None
        self.connected: Optional[bool] = None

    def __repr__(self) -> str:
        return "GrowwReadOnlyClient(mode=READ_ONLY, base_url=%r)" % self.base_url

    def status(self) -> Dict[str, Any]:
        return {
            "mode": self.MODE,
            "order_capable": False,
            "connected": self.connected,
            "token_present": True,
            "last_success": self.last_success,
            "docs_url": DOCS_URL,
            "docs_checked": DOCS_CHECKED,
            "note": "Read-only connection. It cannot create, modify or cancel orders.",
        }

    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        if method.upper() != "GET":
            raise GrowwBlockedError("read-only Groww client refuses %s %s" % (method, path))
        if not any(path == p or (p.endswith("/") and path.startswith(p)) for p in READ_ONLY_PATHS):
            raise GrowwBlockedError("endpoint %s is not on the read-only allowlist" % path)
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        headers = {
            "Authorization": "Bearer " + self._token,
            "Accept": "application/json",
            "X-API-VERSION": API_VERSION,
        }
        try:
            status, text = self._transport("GET", url, headers, self.timeout)
        except GrowwError:
            self.connected = False
            raise
        except Exception as exc:
            self.connected = False
            raise GrowwError("Groww request failed: %s" % redact_secrets(str(exc)), "GROWW_NETWORK")
        try:
            body = json.loads(text) if text else {}
        except ValueError:
            body = {}
        if status in (401, 403):
            self.connected = False
            raise GrowwAuthError(
                "Groww rejected the token (HTTP %d). Access tokens expire daily at 06:00 IST; "
                "generate a new token and update %s locally." % (status, TOKEN_ENV)
            )
        if status == 429:
            self.connected = True
            raise GrowwError("Groww rate limit reached (HTTP 429): wait and retry later", "GROWW_RATE_LIMIT", 429)
        if status >= 500:
            self.connected = False
            raise GrowwError("Groww server error (HTTP %d)" % status, "GROWW_SERVER_ERROR", status)
        if status >= 400:
            self.connected = False
            msg = ""
            if isinstance(body, dict):
                err = body.get("error") or {}
                msg = err.get("message") if isinstance(err, dict) else str(err)
            raise GrowwError("Groww error HTTP %d: %s" % (status, redact_secrets(msg or "request failed")),
                             "GROWW_API_ERROR", status)
        if isinstance(body, dict) and str(body.get("status", "SUCCESS")).upper() == "FAILURE":
            err = body.get("error") or {}
            code = err.get("code", "GROWW_API_ERROR") if isinstance(err, dict) else "GROWW_API_ERROR"
            msg = err.get("message", "Groww returned FAILURE") if isinstance(err, dict) else str(err)
            raise GrowwError(str(msg), str(code), status)
        self.connected = True
        self.last_success = utc_now().isoformat().replace("+00:00", "Z")
        return body.get("payload", body) if isinstance(body, dict) else body

    # ---- read-only endpoints
    def profile(self) -> Any:
        return self._request("GET", "/v1/user/detail")

    def holdings(self) -> Any:
        return self._request("GET", "/v1/holdings/user")

    def positions(self) -> Any:
        return self._request("GET", "/v1/positions/user")

    def margins(self) -> Any:
        return self._request("GET", "/v1/margins/detail/user")

    def orders(self, segment: str = "CASH", page: int = 0, page_size: int = 100) -> Any:
        self._check_segment(segment)
        return self._request("GET", "/v1/order/list",
                             {"segment": segment, "page": page, "page_size": min(int(page_size), 100)})

    def order_status(self, groww_order_id: str, segment: str = "CASH") -> Any:
        self._check_segment(segment)
        if not groww_order_id or "/" in str(groww_order_id):
            raise GrowwError("invalid groww_order_id")
        return self._request("GET", "/v1/order/status/%s" % urllib.parse.quote(str(groww_order_id)),
                             {"segment": segment})

    def order_status_by_reference(self, order_reference_id: str, segment: str = "CASH") -> Any:
        self._check_segment(segment)
        if not _REF_RE.match(str(order_reference_id or "")):
            raise GrowwError("invalid order_reference_id")
        return self._request("GET", "/v1/order/status/reference/%s" % urllib.parse.quote(str(order_reference_id)),
                             {"segment": segment})

    def trades(self, groww_order_id: str, segment: str = "CASH", page: int = 0, page_size: int = 50) -> Any:
        self._check_segment(segment)
        if not groww_order_id or "/" in str(groww_order_id):
            raise GrowwError("invalid groww_order_id")
        return self._request("GET", "/v1/order/trades/%s" % urllib.parse.quote(str(groww_order_id)),
                             {"segment": segment, "page": page, "page_size": min(int(page_size), 50)})

    def quote(self, exchange: str, segment: str, trading_symbol: str) -> Any:
        self._check_market_args(exchange, segment, trading_symbol)
        return self._request("GET", "/v1/live-data/quote",
                             {"exchange": exchange, "segment": segment, "trading_symbol": trading_symbol})

    def ltp(self, exchange: str, segment: str, trading_symbols: List[str]) -> Any:
        self._check_market_args(exchange, segment, trading_symbols[0] if trading_symbols else "")
        if not 1 <= len(trading_symbols) <= 50:
            raise GrowwError("ltp accepts 1 to 50 instruments per call")
        return self._request("GET", "/v1/live-data/ltp",
                             {"exchange": exchange, "segment": segment,
                              "trading_symbols": ",".join(trading_symbols)})

    def ohlc(self, exchange: str, segment: str, trading_symbols: List[str]) -> Any:
        self._check_market_args(exchange, segment, trading_symbols[0] if trading_symbols else "")
        if not 1 <= len(trading_symbols) <= 50:
            raise GrowwError("ohlc accepts 1 to 50 instruments per call")
        return self._request("GET", "/v1/live-data/ohlc",
                             {"exchange": exchange, "segment": segment,
                              "trading_symbols": ",".join(trading_symbols)})

    def historical_candles(self, exchange: str, segment: str, groww_symbol: str,
                           start_time: str, end_time: str, candle_interval: str = "5minute") -> Any:
        self._check_market_args(exchange, segment, groww_symbol)
        if "/" in groww_symbol:
            raise GrowwError("invalid groww_symbol")
        return self._request("GET", "/v1/historical/candles", {
            "exchange": exchange, "segment": segment, "groww_symbol": groww_symbol,
            "start_time": start_time, "end_time": end_time, "candle_interval": candle_interval,
        })

    @staticmethod
    def _check_segment(segment: str) -> None:
        if segment not in SEGMENTS:
            raise GrowwError("segment must be one of %s" % ", ".join(SEGMENTS))

    @classmethod
    def _check_market_args(cls, exchange: str, segment: str, symbol: str) -> None:
        if exchange not in EXCHANGES:
            raise GrowwError("exchange must be one of %s" % ", ".join(EXCHANGES))
        cls._check_segment(segment)
        if not _SYMBOL_RE.match(str(symbol or "").upper()):
            raise GrowwError("invalid trading symbol")

    # ---- explicitly disabled
    def place_order(self, *args: Any, **kwargs: Any) -> None:
        raise GrowwBlockedError(
            "live order placement is disabled by design. Complete the compliance review, "
            "enable it only with explicit authorization and order-specific confirmation."
        )

    modify_order = place_order
    cancel_order = place_order


def build_order_preview(
    trading_symbol: str,
    exchange: str = "NSE",
    segment: str = "CASH",
    product: str = "MIS",
    order_type: str = "LIMIT",
    transaction_type: str = "BUY",
    quantity: int = 1,
    price: Optional[float] = None,
    trigger_price: Optional[float] = None,
    validity: str = "DAY",
    order_reference_id: Optional[str] = None,
    market: str = "india",
    lot_size: int = 1,
    tick_size: float = 0.05,
    planned_stop: Optional[float] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Stage 2 only: validate and show a Groww order payload. Never sends it."""
    errors: List[str] = []
    warnings: List[str] = []
    symbol = str(trading_symbol or "").strip().upper()
    if not _SYMBOL_RE.match(symbol):
        errors.append("invalid trading_symbol")
    if exchange not in EXCHANGES:
        errors.append("exchange must be one of %s" % ", ".join(EXCHANGES))
    if segment not in SEGMENTS:
        errors.append("segment must be one of %s" % ", ".join(SEGMENTS))
    if product not in PRODUCTS:
        errors.append("product must be one of %s" % ", ".join(PRODUCTS))
    if order_type not in ORDER_TYPES:
        errors.append("order_type must be one of %s" % ", ".join(ORDER_TYPES))
    if transaction_type not in TRANSACTION_TYPES:
        errors.append("transaction_type must be one of %s" % ", ".join(TRANSACTION_TYPES))
    if validity not in VALIDITIES:
        errors.append("validity must be one of %s" % ", ".join(VALIDITIES))
    if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
        errors.append("quantity must be a positive whole number")
    elif lot_size > 1 and quantity % lot_size != 0:
        errors.append("quantity must be a multiple of lot size %d" % lot_size)
    if order_type in ("LIMIT", "SL") and (price is None or float(price) <= 0):
        errors.append("LIMIT/SL orders need a positive price")
    if order_type in ("SL", "SL-M") and (trigger_price is None or float(trigger_price) <= 0):
        errors.append("SL/SL-M orders need a positive trigger_price")
    if price is not None and float(price) <= 0:
        errors.append("price must be positive")
    if trigger_price is not None and float(trigger_price) <= 0:
        errors.append("trigger_price must be positive")
    if product == "MIS":
        warnings.append("MIS is an intraday product: the broker squares it off at its own cut-off time")
    ref = order_reference_id or ("dt-" + uuid.uuid4().hex[:24])
    if not _REF_RE.match(ref):
        errors.append("order_reference_id must be 1-32 characters of letters, digits, _ or -")
    if segment == "FNO":
        warnings.append("F&O needs contract, lot size and expiry validation from the instrument master")
    if planned_stop is not None and price is not None and planned_stop >= float(price):
        warnings.append("planned stop is not below the limit price for a long trade")

    payload: Dict[str, Any] = {
        "exchange": exchange,
        "segment": segment,
        "product": product,
        "order_type": order_type,
        "validity": validity,
        "trading_symbol": symbol,
        "transaction_type": transaction_type,
        "quantity": quantity,
        "order_reference_id": ref,
    }
    if price is not None:
        payload["price"] = round(float(price), 2)
    if trigger_price is not None:
        payload["trigger_price"] = round(float(trigger_price), 2)

    worst_case_loss = None
    if planned_stop is not None and price is not None and isinstance(quantity, int):
        worst_case_loss = round((float(price) - float(planned_stop)) * quantity, 2)

    ts = (now or utc_now()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "stage": "ORDER_PREVIEW_ONLY",
        "broker": "groww",
        "market": market,
        "mode": "PAPER_PREVIEW",
        "created_at": ts,
        "endpoint_for_future_review": "POST /v1/order/create",
        "docs_url": DOCS_URL,
        "docs_checked": DOCS_CHECKED,
        "payload": payload,
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "planned_stop": planned_stop,
        "worst_case_planned_loss": worst_case_loss,
        "gates": {
            "risk_passed": False,
            "explicit_user_confirmation": False,
            "broker_side_approval": False,
            "live_execution_enabled": False,
        },
        "sent": False,
        "note": (
            "Preview only. Nothing was sent to Groww. Live order placement is disabled. "
            "Growing a small real Groww balance is not a paper account: any live order uses real money."
        ),
    }


def preview_summary(preview: Dict[str, Any]) -> str:
    p = preview["payload"]
    lines = [
        "GROWW ORDER PREVIEW (NOT SENT) - %s" % ("VALID" if preview["valid"] else "INVALID"),
        "Mode: PAPER PREVIEW. Live execution: DISABLED.",
        "Broker: Groww (%s). Exchange: %s, segment %s, product %s." % (
            preview.get("broker"), p.get("exchange"), p.get("segment"), p.get("product")),
        "Order: %s %s x %s, %s, validity %s, ref %s" % (
            p.get("transaction_type"), p.get("trading_symbol"), p.get("quantity"),
            p.get("order_type"), p.get("validity"), p.get("order_reference_id")),
        "Price: %s, trigger: %s, planned stop: %s, worst-case planned loss: %s" % (
            p.get("price"), p.get("trigger_price"), preview.get("planned_stop"),
            preview.get("worst_case_planned_loss")),
        "Gates: risk=%s user_yes=%s broker_approval=%s live_enabled=%s" % (
            preview["gates"]["risk_passed"], preview["gates"]["explicit_user_confirmation"],
            preview["gates"]["broker_side_approval"], preview["gates"]["live_execution_enabled"]),
    ]
    for e in preview.get("errors", []):
        lines.append("ERROR: " + e)
    for w in preview.get("warnings", []):
        lines.append("WARNING: " + w)
    lines.append(preview["note"])
    return "\n".join(lines)
