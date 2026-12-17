import datetime
import json
import os
import tempfile
import unittest

from _load import load
from _sim_helpers import IST, orb_bars, yahoo_chart_doc
from trader_core import india
from trader_core.markets import to_provider_symbol


def _weekdays_ending(end, n):
    days = []
    d = end
    while len(days) < n:
        if d.weekday() < 5:
            days.append(d)
        d -= datetime.timedelta(days=1)
    return list(reversed(days))


class IndiaSymbols(unittest.TestCase):
    def test_upstream_scripts_keep_nse_dots(self):
        scan = load("trader-scanner", "scan")
        self.assertEqual(scan.to_yahoo("RELIANCE.NS"), "RELIANCE.NS")
        self.assertEqual(scan.to_yahoo("^NSEI"), "^NSEI")
        self.assertEqual(scan.to_yahoo("BRK.B"), "BRK-B")
        entry = load("trader-entry", "entry")
        self.assertEqual(entry.yahoo_symbol("RELIANCE.NS"), "RELIANCE.NS")
        self.assertEqual(entry.yahoo_symbol("BRK.B"), "BRK-B")
        alerts = load("trader-alerts", "alerts")
        self.assertIn("RELIANCE.NS", alerts.yahoo_url("RELIANCE.NS"))
        self.assertIn("BRK-B", alerts.yahoo_url("BRK.B"))
        news = load("trader-news", "news")
        self.assertEqual(news.yahoo_symbol("RELIANCE.NS"), "RELIANCE.NS")
        tm = load("trader-timemachine", "timemachine")
        self.assertIn("RELIANCE.NS", tm.chart_url("RELIANCE.NS"))
        self.assertIn("BRK-B", tm.chart_url("BRK.B"))
        self.assertEqual(to_provider_symbol("RELIANCE.NS", "india"), "RELIANCE.NS")


class IndiaQuote(unittest.TestCase):
    def setUp(self):
        self.now = datetime.datetime(2026, 10, 19, 6, 5, tzinfo=datetime.timezone.utc)
        self.doc = yahoo_chart_doc(
            [{"time": datetime.datetime(2026, 10, 19, 11, 30, tzinfo=IST),
              "open": 2940, "high": 2960, "low": 2935, "close": 2950.5}],
            "RELIANCE.NS", price=2950.5, prev_close=2930.0,
            market_time=datetime.datetime(2026, 10, 19, 6, 0, tzinfo=datetime.timezone.utc),
        )

    def test_quote_in_rupees_with_freshness(self):
        rows = india.quote(["RELIANCE.NS", "^NSEI"], self.now,
                           fetch=lambda url: json.dumps(self.doc))
        self.assertEqual(rows[0]["symbol"], "RELIANCE.NS")
        self.assertEqual(rows[0]["display_price"], "\u20b92,950.50")
        self.assertEqual(rows[0]["status"], "FRESH")
        self.assertEqual(rows[0]["currency"], "INR")
        self.assertEqual(rows[0]["market"], "india")
        self.assertIn("unofficial", rows[0]["warnings"][0])

    def test_quote_stale_and_unavailable(self):
        stale_now = datetime.datetime(2026, 10, 19, 8, 0, tzinfo=datetime.timezone.utc)
        rows = india.quote(["RELIANCE.NS"], stale_now, fetch=lambda url: json.dumps(self.doc))
        self.assertEqual(rows[0]["status"], "DATA_STALE")
        self.assertTrue(any("stale" in w for w in rows[0]["warnings"]))

        def boom(url):
            raise OSError("network down")
        rows = india.quote(["RELIANCE.NS"], self.now, fetch=boom)
        self.assertEqual(rows[0]["status"], "DATA_UNAVAILABLE")
        self.assertNotIn("price", rows[0])


class IndiaDaily(unittest.TestCase):
    def setUp(self):
        days = _weekdays_ending(datetime.date(2026, 10, 16), 40)
        closes = []
        for i in range(40):
            if i < 38:
                closes.append(100.0 + 0.1 * (i % 3))
            elif i == 38:
                closes.append(100.5)
            else:
                closes.append(110.0)
        bars = []
        prev = closes[0]
        for d, c in zip(days, closes):
            t = datetime.datetime.combine(d, datetime.time(9, 15), tzinfo=IST)
            bars.append({"time": t, "open": prev, "high": max(prev, c) + 0.1,
                         "low": min(prev, c) - 0.1, "close": c})
            prev = c
        self.doc = yahoo_chart_doc(bars, "RELIANCE.NS", price=110.0, prev_close=100.5)
        flat = [{"time": b["time"], "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0}
                for b in bars]
        self.flat_doc = yahoo_chart_doc(flat, "FAIL.NS", price=100.0, prev_close=100.0)

        class FakeScan:
            @staticmethod
            def parse_spark(text, wanted):
                doc = json.loads(text)
                out = {}
                symbols = doc.get("requested") or []
                for ys in symbols:
                    src = doc["docs"].get(ys)
                    if src:
                        res = src["chart"]["result"][0]
                        out[wanted.get(ys, ys)] = {
                            "t": res["timestamp"], "c": res["indicators"]["quote"][0]["close"],
                            "meta": res["meta"],
                        }
                return out
        self.scan = FakeScan()
        self.now = datetime.datetime(2026, 10, 18, 12, 0, tzinfo=datetime.timezone.utc)
        self.bundle = {
            "chart": {"result": [self.doc["chart"]["result"][0] | {"meta": dict(self.doc["chart"]["result"][0]["meta"], symbol="RELIANCE.NS")}], "error": None},
        }

    def _fake_fetch(self, url):
        items = []
        for ys, doc in (("RELIANCE.NS", self.doc), ("FAIL.NS", self.flat_doc)):
            res = doc["chart"]["result"][0]
            items.append({"symbol": ys, "response": [res]})
        return json.dumps({"spark": {"result": items, "error": None}})

    def test_daily_scan_finds_breakout_and_explains_failures(self):
        res = india.daily(["RELIANCE.NS", "FAIL.NS"], self.now, 0, 0,
                          fetch=self._fake_fetch)
        by_sym = {r["symbol"]: r for r in res["evaluated"]}
        self.assertTrue(by_sym["RELIANCE.NS"]["passed"])
        self.assertIn("breakout_20d", by_sym["RELIANCE.NS"]["setups"])
        self.assertIn("breakout", by_sym["RELIANCE.NS"]["reason"])
        self.assertFalse(by_sym["FAIL.NS"]["passed"])
        self.assertEqual(by_sym["FAIL.NS"]["reason"], "no setup rule matched")
        self.assertEqual(res["hits"], ["RELIANCE.NS"])
        self.assertEqual(res["currency"], "INR")
        self.assertIn("unofficial", res["warnings"][0])
        # Patched upstream scanner is used for find_setups
        self.assertTrue(hasattr(india._load_scanner(), "find_setups"))

    def test_daily_offline_and_missing_symbol(self):
        bundle = {"RELIANCE.NS": self.doc}
        d = tempfile.mkdtemp()
        path = os.path.join(d, "bundle.json")
        with open(path, "w") as fh:
            json.dump(bundle, fh)
        res = india.daily(["RELIANCE.NS", "^NSEI"], self.now, 0, 0, offline=path)
        by_sym = {r["symbol"]: r for r in res["evaluated"]}
        self.assertTrue(by_sym["RELIANCE.NS"]["passed"])
        self.assertEqual(by_sym["^NSEI"]["reason"], "DATA_UNAVAILABLE")


class IndiaORB(unittest.TestCase):
    def setUp(self):
        self.day = datetime.date(2026, 10, 19)
        self.bundle = {
            "RELIANCE.NS": yahoo_chart_doc(orb_bars(self.day, 102.0, "09:35"), "RELIANCE.NS"),
            "WAIT.NS": yahoo_chart_doc(orb_bars(self.day, 102.0, None), "WAIT.NS"),
        }
        self.now = datetime.datetime(2026, 10, 19, 4, 0, tzinfo=datetime.timezone.utc)  # 09:30 IST

    def test_triggered_waiting_and_reasons(self):
        res = india.orb(["RELIANCE.NS", "WAIT.NS"], self.day, "10:00", 15, self.now,
                        fetch=lambda url: json.dumps(self.bundle.get(
                            "RELIANCE.NS" if "RELIANCE.NS" in url else "WAIT.NS")))
        by_sym = {r["symbol"]: r for r in res["results"]}
        self.assertEqual(by_sym["RELIANCE.NS"]["status"], "TRIGGERED")
        self.assertEqual(by_sym["RELIANCE.NS"]["trigger_time"], "09:35")
        self.assertEqual(by_sym["RELIANCE.NS"]["range_high"], 102.0)
        self.assertEqual(by_sym["WAIT.NS"]["status"], "WAITING")
        self.assertIn("closed above", by_sym["WAIT.NS"]["reason"])
        self.assertIn("unofficial", res["warning"])

    def test_before_first_close_returns_waiting(self):
        res = india.orb(["RELIANCE.NS"], self.day, "09:32", 15, self.now, fetch=lambda u: "{}")
        self.assertEqual(res["status"], "WAITING")
        self.assertIn("09:15 to 09:30", res["reason"])

    def test_expired_and_non_trading_day(self):
        res = india.orb(["WAIT.NS"], self.day, "15:30", 15, self.now,
                        fetch=lambda u: json.dumps(self.bundle["WAIT.NS"]))
        self.assertEqual(res["results"][0]["status"], "EXPIRED")
        sunday = india.orb(["RELIANCE.NS"], datetime.date(2026, 10, 18), "10:00", 15, self.now)
        self.assertEqual(sunday["status"], "CLOSED")

    def test_no_data_is_reported_not_invented(self):
        res = india.orb(["MISSING.NS"], self.day, "10:00", 15, self.now,
                        fetch=lambda u: json.dumps({"chart": {"result": None, "error": {"description": "not found"}}}))
        self.assertEqual(res["results"][0]["status"], "NO_DATA")


if __name__ == "__main__":
    unittest.main()
