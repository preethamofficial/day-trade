"""India market adaptation (NSE profile), isolated from US defaults.

  python3 -m trader_core.india quote RELIANCE.NS ^NSEI --json
  python3 -m trader_core.india daily --symbols RELIANCE.NS,^NSEI --min-price 0 --min-volume 0
  python3 -m trader_core.india orb --symbols RELIANCE.NS --at 09:45 --offline FILE

Rules:
  - timezone Asia/Kolkata (no daylight saving), session 09:15 to 15:30 IST
  - NSE Yahoo symbols keep the dot: RELIANCE.NS, ^NSEI, ^NSEBANK
  - prices and money print in rupees
  - no SEC or Pelosi functions
  - Yahoo data is free and unofficial; every result shows source and time
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

from .markets import (
    format_price, get_profile, is_trading_day, normalize_symbol, parse_hhmm,
    quote_provenance, to_provider_symbol,
)
from .workspace import build_envelope, atomic_write_json

UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
YAHOO_HOSTS = ("https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com")
IST = get_profile("india").tz()
SETUP_LABELS = {
    "breakout_20d": "breakout: closed above the highest close of the prior 20 sessions",
    "bull_flag": "up more than 10% then 5 tight sessions",
    "reclaim_ma20": "closed back above the 20-day average",
    "oversold": "RSI 14 under 30",
    "oversold_bounce": "RSI was oversold yesterday and closed up today",
}


class IndiaError(Exception):
    pass


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_scanner():
    path = os.path.join(_project_root(), "trader-scanner", "scan.py")
    spec = importlib.util.spec_from_file_location("trader_scan_india", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _urllib_get(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def chart_url(symbol: str, rng: str = "1d", interval: str = "1d", host: str = "query2") -> str:
    ys = to_provider_symbol(symbol, "india")
    return "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=%s" % (
        host, urllib.parse.quote(ys), rng, interval)


def spark_url(symbols: List[str], rng: str = "3mo", interval: str = "1d") -> str:
    ys = [to_provider_symbol(s, "india") for s in symbols]
    return "https://query2.finance.yahoo.com/v7/finance/spark?symbols=%s&range=%s&interval=%s" % (
        ",".join(urllib.parse.quote(s) for s in ys), rng, interval)


def _fetch_text(url: str, timeout: int = 20) -> str:
    last = None
    for attempt in range(2):
        try:
            return _urllib_get(url, timeout)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code == 429 and attempt == 0:
                continue
            if exc.code >= 500 and attempt == 0:
                continue
            break
        except Exception as exc:
            last = exc
            break
    raise IndiaError("Yahoo request failed: %s" % last)


def _parse_iso_epoch(text: str) -> datetime:
    dt = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def parse_quote(doc: Dict[str, Any], symbol: str, now_utc: datetime) -> Dict[str, Any]:
    """Yahoo chart JSON -> quote record with provenance."""
    chart = (doc or {}).get("chart") or {}
    result = chart.get("result") or []
    if not result:
        err = chart.get("error") or {}
        raise IndiaError("no data for %s: %s" % (symbol, err.get("description", "unknown ticker")))
    res = result[0]
    meta = res.get("meta") or {}
    price = meta.get("regularMarketPrice")
    t = meta.get("regularMarketTime")
    data_time = datetime.datetime.fromtimestamp(t, tz=datetime.timezone.utc) if t else None
    if price is None:
        q = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
        closes = [c for c in (q.get("close") or []) if c is not None]
        if not closes:
            raise IndiaError("no price for %s" % symbol)
        price = closes[-1]
        stamps = res.get("timestamp") or []
        if stamps:
            data_time = datetime.datetime.fromtimestamp(stamps[-1], tz=datetime.timezone.utc)
    profile = get_profile("india")
    prov = quote_provenance(profile, "Yahoo Finance chart (free, unofficial)", data_time, now_utc)
    return {
        "symbol": normalize_symbol(symbol, "india"),
        "market": "india",
        "price": round(float(price), 2),
        "previous_close": meta.get("previousClose") or meta.get("chartPreviousClose"),
        "currency": "INR",
        "display_price": format_price(profile, float(price)),
        "data_time": prov["data_time"],
        "status": prov["status"],
        "provenance": prov,
        "exchange": meta.get("exchangeName"),
        "warnings": [
            "Yahoo NSE data is free and unofficial, not exchange-grade real-time; check your broker.",
        ] + (["quote is stale or undated"] if not prov["fresh"] else []),
    }


def quote(symbols: List[str], now_utc: Optional[datetime] = None,
          offline: Optional[str] = None, fetch: Optional[Callable[[str], str]] = None) -> List[Dict[str, Any]]:
    now = now_utc or datetime.datetime.now(datetime.timezone.utc)
    fetch = fetch or _fetch_text
    out = []
    for sym in symbols:
        norm = normalize_symbol(sym, "india")
        try:
            if offline:
                with open(offline, encoding="utf-8") as fh:
                    bundle = json.load(fh)
                doc = bundle.get(norm) if isinstance(bundle, dict) else None
                if doc is None:
                    raise IndiaError("no offline data for %s" % norm)
            else:
                doc = json.loads(fetch(chart_url(norm, "1d", "1d")))
            out.append(parse_quote(doc, norm, now))
        except Exception as exc:
            out.append({"symbol": norm, "market": "india", "status": "DATA_UNAVAILABLE",
                        "error": str(exc), "warnings": ["no quote available; do not guess a price"]})
    return out


def _series_from_result(res: Dict[str, Any]) -> Dict[str, Any]:
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
    stamps = res.get("timestamp") or []
    n = len(stamps)

    def col(key: str) -> List[Optional[float]]:
        vals = q.get(key)
        if not isinstance(vals, list):
            return [None] * n
        return list(vals) + [None] * (n - len(vals))

    return {"t": list(stamps), "o": col("open"), "h": col("high"), "l": col("low"),
            "c": col("close"), "v": col("volume"), "meta": res.get("meta") or {}}


def parse_chart_bars(doc: Dict[str, Any], symbol: str) -> Dict[str, Any]:
    chart = (doc or {}).get("chart") or {}
    res = chart.get("result") or []
    if not res:
        err = chart.get("error") or {}
        raise IndiaError("no data for %s: %s" % (symbol, err.get("description", "unknown ticker")))
    return _series_from_result(res[0])


def parse_daily(doc: Dict[str, Any], symbol: str, now_utc: datetime) -> Dict[str, Any]:
    """Complete daily closes in IST. Today's bar is dropped until 15:30 IST."""
    series = parse_chart_bars(doc, symbol)
    now_local = now_utc.astimezone(IST)
    today = now_local.date()
    day_close = get_profile("india").close_time
    hh, mm = parse_hhmm(day_close)
    today_done = now_local.time() >= datetime.time(hh, mm)
    closes: Dict[datetime.date, float] = {}
    for ts, c in zip(series["t"], series["c"]):
        if c is None:
            continue
        d = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).astimezone(IST).date()
        if d > today or (d == today and not today_done):
            continue
        closes[d] = float(c)
    return {"symbol": normalize_symbol(symbol, "india"), "closes": sorted(closes.items()),
            "meta": series["meta"]}


def daily(symbols: List[str], now_utc: Optional[datetime] = None, min_price: float = 0.0,
          min_volume: int = 0, offline: Optional[str] = None,
          fetch: Optional[Callable[[str], str]] = None) -> Dict[str, Any]:
    """Daily setups for NSE symbols, reusing the upstream scanner's setup rules."""
    scan = _load_scanner()
    now = now_utc or datetime.datetime.now(datetime.timezone.utc)
    fetch = fetch or _fetch_text
    wanted: Dict[str, str] = {}
    for s in symbols:
        norm = normalize_symbol(s, "india")
        wanted[to_provider_symbol(norm, "india")] = norm
    if offline:
        with open(offline, encoding="utf-8") as fh:
            doc = json.load(fh)
        data = {}
        for norm in wanted.values():
            if norm in doc:
                data[norm] = parse_chart_bars(doc[norm], norm)
    else:
        text = fetch(spark_url(list(wanted.keys())))
        data = scan.parse_spark(text, wanted)
    hits, evaluated = [], []
    for sym in symbols:
        norm = normalize_symbol(sym, "india")
        series = data.get(norm)
        if not series:
            evaluated.append({"symbol": norm, "passed": False, "reason": "DATA_UNAVAILABLE"})
            continue
        # Use IST dates, not the US clock in the upstream helper
        now_local = now.astimezone(IST)
        today = now_local.date()
        today_done = now_local.time() >= datetime.time(15, 30)
        closes_map: Dict[datetime.date, float] = {}
        for ts, c in zip(series["t"], series["c"]):
            if c is None:
                continue
            d = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).astimezone(IST).date()
            if d > today or (d == today and not today_done):
                continue
            closes_map[d] = float(c)
        bars = sorted(closes_map.items())
        meta = series.get("meta") or {}
        price = meta.get("regularMarketPrice", bars[-1][1] if bars else None)
        vol = meta.get("regularMarketVolume")
        reasons: List[str] = []
        if price is None:
            evaluated.append({"symbol": norm, "passed": False, "reason": "no price"})
            continue
        if price < min_price:
            reasons.append("price below min_price")
        if min_volume > 0 and (vol is None or vol < min_volume):
            reasons.append("volume below min_volume")
        if len(bars) < 30:
            reasons.append("fewer than 30 completed daily candles")
        if reasons:
            evaluated.append({"symbol": norm, "passed": False, "reason": "; ".join(reasons)})
            continue
        closes = [c for _, c in bars]
        tags, nums = scan.find_setups(closes)
        passed = bool(tags)
        evaluated.append({
            "symbol": norm, "passed": passed,
            "reason": ", ".join(SETUP_LABELS.get(t, t) for t in tags) if passed
            else "no setup rule matched",
            "setups": tags, "price": round(closes[-1], 2),
            "display_price": format_price(get_profile("india"), closes[-1]),
            "close_date": bars[-1][0].isoformat(),
            "rsi": round(nums["rsi"], 1) if nums["rsi"] is not None else None,
        })
        if passed:
            hits.append(evaluated[-1])
    return {
        "market": "india", "timezone": "Asia/Kolkata", "currency": "INR",
        "generated_at": now.isoformat(),
        "source": "Yahoo Finance spark (free, unofficial)",
        "hits": [h["symbol"] for h in hits],
        "evaluated": evaluated,
        "warnings": ["Yahoo NSE data is free and unofficial; check against your broker."],
    }


def _ist_bars_from_chart(doc: Dict[str, Any], symbol: str) -> List[Dict[str, Any]]:
    series = parse_chart_bars(doc, symbol)
    bars = []
    for ts, o, h, l, c in zip(series["t"], series["o"], series["h"], series["l"], series["c"]):
        if None in (o, h, l, c):
            continue
        t = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).astimezone(IST)
        bars.append({"time": t, "open": float(o), "high": float(h), "low": float(l), "close": float(c)})
    bars.sort(key=lambda b: b["time"])
    return bars


def orb(symbols: List[str], day: Optional[datetime.date] = None, at: Optional[str] = None,
        or_minutes: int = 15, now_utc: Optional[datetime] = None,
        offline: Optional[str] = None, fetch: Optional[Callable[[str], str]] = None) -> Dict[str, Any]:
    """NSE opening-range breakout check: range is the first 15 minutes from 09:15 IST."""
    profile = get_profile("india")
    now = now_utc or datetime.datetime.now(datetime.timezone.utc)
    now_local = now.astimezone(IST)
    day = day or now_local.date()
    if or_minutes < 5 or or_minutes % 5 or or_minutes > 120:
        raise IndiaError("or_minutes must be a multiple of 5 from 5 to 120")
    if not is_trading_day(profile, day):
        return {"market": "india", "date": day.isoformat(), "status": "CLOSED",
                "reason": "not a Mon-Fri trading day", "results": []}
    open_dt = datetime.datetime.combine(day, datetime.time(9, 15), tzinfo=IST)
    close_dt = datetime.datetime.combine(day, datetime.time(15, 30), tzinfo=IST)
    if at:
        hh, mm = parse_hhmm(at)
        cutoff = datetime.datetime.combine(day, datetime.time(hh, mm), tzinfo=IST)
    else:
        if day == now_local.date():
            cutoff = now_local.replace(second=0, microsecond=0)
        else:
            cutoff = close_dt
    range_end = open_dt + datetime.timedelta(minutes=or_minutes)
    first_close = range_end + datetime.timedelta(minutes=5)
    if cutoff < first_close:
        return {"market": "india", "date": day.isoformat(), "status": "WAITING",
                "reason": "opening range runs 09:15 to %s IST; first bar after it closes at %s IST"
                          % (range_end.strftime("%H:%M"), first_close.strftime("%H:%M")),
                "results": []}
    fetch = fetch or _fetch_text
    results = []
    for sym in symbols:
        norm = normalize_symbol(sym, "india")
        try:
            if offline:
                with open(offline, encoding="utf-8") as fh:
                    bundle = json.load(fh)
                if norm not in bundle:
                    raise IndiaError("no offline data for %s" % norm)
                doc = bundle[norm]
            else:
                doc = json.loads(fetch(chart_url(norm, "5d", "5m")))
            bars = [b for b in _ist_bars_from_chart(doc, norm) if b["time"].date() == day]
        except Exception as exc:
            results.append({"symbol": norm, "status": "NO_DATA", "reason": str(exc)})
            continue
        range_bars = [b for b in bars if b["time"] >= open_dt and b["time"] < range_end]
        expected_range = or_minutes // 5
        r_high = max((b["high"] for b in range_bars), default=None)
        r_low = min((b["low"] for b in range_bars), default=None)
        base = {"symbol": norm, "date": day.isoformat(), "range_high": r_high, "range_low": r_low,
                "range_bars": len(range_bars), "required_range_bars": expected_range,
                "display_range": ("%s to %s" % (format_price(profile, r_low or 0), format_price(profile, r_high or 0)))
                if range_bars else None}
        if len(range_bars) < expected_range:
            results.append(dict(base, status="NO_DATA",
                                reason="only %d of %d opening-range bars present" % (len(range_bars), expected_range)))
            continue
        trigger = None
        for b in bars:
            if b["time"] < range_end:
                continue
            if (b["time"] + datetime.timedelta(minutes=5)) > cutoff:
                break
            if b["close"] > r_high:
                trigger = b
                break
        if trigger:
            results.append(dict(base, status="TRIGGERED",
                                reason="first %d-minute close above range high" % 5,
                                trigger_time=trigger["time"].strftime("%H:%M"),
                                trigger_price=trigger["close"],
                                display_trigger=format_price(profile, trigger["close"])))
        elif cutoff >= close_dt:
            results.append(dict(base, status="EXPIRED", reason="session ended without a close above the range high"))
        else:
            results.append(dict(base, status="WAITING",
                                reason="no completed bar after the range has closed above %s yet"
                                       % format_price(profile, r_high)))
    return {
        "market": "india", "date": day.isoformat(), "timezone": "Asia/Kolkata",
        "cutoff_ist": cutoff.strftime("%Y-%m-%d %H:%M"),
        "source": "Yahoo Finance 5-minute chart (free, unofficial)",
        "warning": "Yahoo NSE data is free, unofficial and may lag; verify with your broker.",
        "results": results,
    }


def _parse_now(text: Optional[str]) -> datetime:
    if not text:
        return datetime.datetime.now(datetime.timezone.utc)
    t = text.strip().replace("Z", "+00:00")
    dt = datetime.datetime.fromisoformat(t)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(datetime.timezone.utc)


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="trader_core.india", description="India NSE market tools (paper only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("quote", help="quote NSE symbols in rupees")
    q.add_argument("symbols", nargs="+")
    q.add_argument("--now")
    q.add_argument("--offline")
    q.add_argument("--json", action="store_true")
    q.add_argument("--write")
    d = sub.add_parser("daily", help="daily NSE scan")
    d.add_argument("--symbols", required=True)
    d.add_argument("--min-price", type=float, default=0.0)
    d.add_argument("--min-volume", type=int, default=0)
    d.add_argument("--now")
    d.add_argument("--offline")
    d.add_argument("--json", action="store_true")
    d.add_argument("--write")
    o = sub.add_parser("orb", help="NSE opening-range breakout check")
    o.add_argument("--symbols", required=True)
    o.add_argument("--date", help="YYYY-MM-DD (IST)")
    o.add_argument("--at", help="cutoff HH:MM IST")
    o.add_argument("--or-minutes", type=int, default=15)
    o.add_argument("--now")
    o.add_argument("--offline")
    o.add_argument("--json", action="store_true")
    o.add_argument("--write")
    a = p.parse_args(argv)
    try:
        now = _parse_now(getattr(a, "now", None))
        if a.cmd == "quote":
            rows = quote(a.symbols, now, a.offline)
            doc = {"market": "india", "generated_at": now.isoformat(), "quotes": rows}
            if a.write:
                env = build_envelope("india_quotes", rows[0]["symbol"] if rows else "", "india",
                                     "Yahoo Finance chart (free, unofficial)", doc,
                                     data_as_of=rows[0].get("data_time") if rows else None,
                                     timezone_name="Asia/Kolkata", warnings=rows[0].get("warnings") if rows else [])
                atomic_write_json(a.write, env)
            if a.json:
                print(json.dumps(doc, indent=2))
            else:
                for r in rows:
                    if r.get("status") == "DATA_UNAVAILABLE":
                        print("%-14s DATA_UNAVAILABLE: %s" % (r["symbol"], r.get("error")))
                    else:
                        print("%-14s %s  %s  [%s]  %s" % (
                            r["symbol"], r["display_price"], r["data_time"] or "undated",
                            r["status"], "Yahoo Finance (free, unofficial)"))
                print("NSE data from Yahoo is free and unofficial. Check your broker before acting.")
            return 0 if any(r.get("price") is not None for r in rows) else 1
        if a.cmd == "daily":
            syms = [s.strip() for s in a.symbols.split(",") if s.strip()]
            res = daily(syms, now, a.min_price, a.min_volume, a.offline)
            if a.write:
                env = build_envelope("india_daily_scan", ",".join(res["hits"]), "india",
                                     res["source"], {k: v for k, v in res.items() if k not in ("source",)},
                                     data_as_of=now.isoformat(), timezone_name="Asia/Kolkata",
                                     warnings=res["warnings"])
                if a.write:
                    atomic_write_json(a.write, env)
            if a.json:
                print(json.dumps(res, indent=2))
            else:
                for row in res["evaluated"]:
                    mark = "PASS" if row["passed"] else "FAIL"
                    print("%-14s %s  %s" % (row["symbol"], mark, row["reason"]))
                print("Hits: %d. %s" % (len(res["hits"]), res["warnings"][0]))
            return 0 if res["hits"] else 1
        if a.cmd == "orb":
            syms = [s.strip() for s in a.symbols.split(",") if s.strip()]
            day = datetime.date.fromisoformat(a.date) if a.date else None
            res = orb(syms, day, a.at, a.or_minutes, now, a.offline)
            if a.write:
                env = build_envelope("india_orb_scan", ",".join(syms), "india", res.get("source", ""),
                                     res, data_as_of=res.get("cutoff_ist") or res.get("date"),
                                     timezone_name="Asia/Kolkata", warnings=[res.get("warning", "")] if res.get("warning") else [])
                atomic_write_json(a.write, env)
            if a.json:
                print(json.dumps(res, indent=2))
            else:
                print("NSE opening range on %s, cutoff %s IST" % (res.get("date"), res.get("cutoff_ist", "n/a")))
                if res.get("reason"):
                    print("%s: %s" % (res.get("status"), res["reason"]))
                for r in res.get("results", []):
                    print("%-14s %s  %s" % (r["symbol"], r["status"], r["reason"]))
                if res.get("warning"):
                    print(res["warning"])
            return 0 if any(r.get("status") == "TRIGGERED" for r in res.get("results", [])) else 1
    except (IndiaError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
