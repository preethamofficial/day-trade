"""Deterministic synthetic candle builders for simulator and India tests."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
NY = ZoneInfo("America/New_York")


def ist_ts(day, hhmm, minutes=0):
    hh, mm = (int(x) for x in hhmm.split(":"))
    dt = datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST) + timedelta(minutes=minutes)
    return dt.isoformat()


def bar(t, o, h, l, c, v=1000, received_at=None):
    d = {"time": t, "open": o, "high": h, "low": l, "close": c, "volume": v}
    if received_at is not None:
        d["received_at"] = received_at
    return d


def day_bars(day, closes):
    """Simple bars from a list of closes; each bar opens at the prior close."""
    out = []
    prev = closes[0]
    for i, (t, c) in enumerate(closes):
        hi = max(prev, c) + 0.2
        lo = min(prev, c) - 0.2
        out.append(bar(t, prev, hi, lo, c))
        prev = c
    return out


def breakout_day(day, prefix="AAA", entry=103.0):
    """Bars that signal a breakout on the 09:30 close and fill at 09:35 open.

    Returns (bars, info). With the default engine settings the entry fills at
    103.0, stop is 101.97 (1%), target is 105.06 (2R).
    """
    times = [ist_ts(day, "09:15", i * 5) for i in range(6)]
    times += [ist_ts(day, "09:50", 0), ist_ts(day, "09:55", 0), ist_ts(day, "10:00", 0)]
    # A rising base lets prior highs be simple
    bars = [
        bar(times[0], 100.0, 101.0, 99.5, 100.5),
        bar(times[1], 100.5, 101.5, 99.5, 101.0),
        bar(times[2], 101.0, 101.5, 100.0, 101.0),
        bar(times[3], 101.0, 103.5, 100.8, 103.0),   # signal bar, close breaks 101.5
        bar(times[4], 103.0, 103.4, 102.8, 103.0),   # entry at open 103.0
        bar(times[5], 103.0, 103.6, 102.9, 103.2),
        bar(times[6], 103.2, 103.5, 102.0, 102.5),
        bar(times[7], 102.5, 102.8, 101.5, 101.8),
        bar(times[8], 101.8, 102.0, 101.0, 101.2),
    ]
    return bars


def target_day(day):
    """Like breakout_day but the 09:40 bar hits the target."""
    bars = breakout_day(day)
    bars[5] = bar(bars[5]["time"], 103.0, 105.5, 102.9, 105.2)
    return bars


def stop_day(day):
    """Like breakout_day but the 09:40 bar hits the stop."""
    bars = breakout_day(day)
    bars[5] = bar(bars[5]["time"], 103.0, 103.3, 101.5, 101.6)
    return bars


def both_day(day):
    """One bar touches both the stop and the target: engine must take the stop first."""
    bars = breakout_day(day)
    bars[5] = bar(bars[5]["time"], 103.0, 107.0, 101.0, 105.0)
    return bars


def orb_bars(day, symbol_range_high=102.0, close_above_time=None, last_time="15:25"):
    """NSE 5-minute bars from 09:15 to last_time for ORB tests."""
    out = []
    hh, mm = 9, 15
    cur = datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)
    end = datetime(day.year, day.month, day.day, 15, 25, tzinfo=IST)
    i = 0
    while cur <= end:
        if cur < end and i == 0:
            out.append({"time": cur, "open": 100.0, "high": 101.0, "low": 99.5, "close": 100.5})
        elif cur < end and i == 1:
            out.append({"time": cur, "open": 100.5, "high": symbol_range_high, "low": 100.0, "close": 101.0})
        elif cur < end and i == 2:
            out.append({"time": cur, "open": 101.0, "high": 101.5, "low": 100.2, "close": 101.2})
        else:
            close = 101.0
            if close_above_time and cur.strftime("%H:%M") >= close_above_time:
                close = symbol_range_high + 0.5
            out.append({"time": cur, "open": close - 0.2, "high": close + 0.3,
                        "low": close - 0.5, "close": close})
        cur += timedelta(minutes=5)
        i += 1
    return out


def yahoo_chart_doc(bars, symbol="RELIANCE.NS", currency="INR", price=None, prev_close=100.0,
                    market_time=None):
    stamps, o, h, l, c, v = [], [], [], [], [], []
    for b in bars:
        dt = b["time"]
        if isinstance(dt, str):
            dt = datetime.fromisoformat(dt)
        stamps.append(int(dt.timestamp()))
        o.append(b["open"]); h.append(b["high"]); l.append(b["low"]); c.append(b["close"])
        v.append(b.get("volume", 1000))
    meta = {"currency": currency, "symbol": symbol, "exchangeName": "NSI",
            "regularMarketPrice": price if price is not None else (c[-1] if c else None),
            "previousClose": prev_close, "regularMarketVolume": 1234567}
    if market_time is not None:
        meta["regularMarketTime"] = int(market_time.timestamp())
    return {"chart": {"result": [{"meta": meta, "timestamp": stamps,
                                  "indicators": {"quote": [{"open": o, "high": h, "low": l,
                                                             "close": c, "volume": v}]}}],
                      "error": None}}
