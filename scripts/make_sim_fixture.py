#!/usr/bin/env python3
"""Generate the offline simulator fixture candles.

Writes tests/fixtures/trader-simulator/india-sample.json with synthetic
NSE 5-minute bars for RELIANCE.NS on 2026-10-19. The bars form a breakout
at the 09:30 IST close with the entry at the 09:35 open and a target hit on
the 09:40 bar, so a paper simulator smoke run produces one closed trade.

This fixture is synthetic test data, not real market data.
"""

import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
DAY = datetime(2026, 10, 19, 9, 15, tzinfo=IST)


def _bar(minutes, o, h, l, c, v=1000):
    t = DAY + timedelta(minutes=minutes)
    return {"time": t.isoformat(), "open": o, "high": h, "low": l, "close": c, "volume": v}


def build_candles():
    bars = [
        _bar(0, 100.0, 101.0, 99.5, 100.5),
        _bar(5, 100.5, 101.5, 99.5, 101.0),
        _bar(10, 101.0, 101.5, 100.0, 101.0),
        _bar(15, 101.0, 103.5, 100.8, 103.0),   # signal bar: close breaks prior highs
        _bar(20, 103.0, 103.4, 102.8, 103.0),   # entry at open 103.0
        _bar(25, 103.0, 105.5, 102.9, 105.2),   # target hit
        _bar(30, 105.2, 105.5, 104.0, 104.8),
        _bar(35, 104.8, 105.0, 103.5, 103.8),
        _bar(40, 103.8, 104.0, 103.0, 103.5),
    ]
    return {"RELIANCE.NS": bars}


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(root, "tests", "fixtures", "trader-simulator", "india-sample.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    doc = {
        "note": "Synthetic NSE 5-minute bars for offline paper simulator checks, not real market data.",
        "candles": build_candles(),
    }
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    print("wrote %s" % out)


if __name__ == "__main__":
    main()
