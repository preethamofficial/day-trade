import unittest
from datetime import date, datetime, timezone

from trader_core import markets
from trader_core.markets import (
    detect_market, format_price, get_profile, is_trading_day, normalize_symbol,
    quote_provenance, round_to_tick, session_state, to_provider_symbol,
)
from trader_core.workspace import ArtifactError, safe_path


class Markets(unittest.TestCase):
    def test_profiles_exist_and_have_explicit_currency(self):
        self.assertEqual(markets.market_keys(), ("us", "india", "crypto", "forex"))
        self.assertEqual(get_profile("us").currency, "USD")
        self.assertEqual(get_profile("india").currency, "INR")
        self.assertEqual(get_profile("india").timezone, "Asia/Kolkata")
        self.assertEqual(get_profile("crypto").timezone, "UTC")
        self.assertEqual(get_profile("forex").timezone, "UTC")
        with self.assertRaises(ValueError):
            get_profile("mars")

    def test_symbol_rules_per_market(self):
        self.assertEqual(normalize_symbol("RELIANCE.NS", "india"), "RELIANCE.NS")
        self.assertEqual(to_provider_symbol("RELIANCE.NS", "india"), "RELIANCE.NS")
        self.assertEqual(to_provider_symbol("^NSEI", "india"), "^NSEI")
        self.assertEqual(to_provider_symbol("brk.b", "us"), "BRK-B")
        self.assertEqual(to_provider_symbol("BTC-USD", "crypto"), "BTC-USD")
        self.assertEqual(to_provider_symbol("USDINR=X", "forex"), "USDINR=X")
        for bad in ("", "../etc", "A B", "A;B", None):
            with self.assertRaises(ValueError):
                normalize_symbol(bad, "india")

    def test_market_detection(self):
        self.assertEqual(detect_market("RELIANCE.NS"), "india")
        self.assertEqual(detect_market("^NSEI"), "india")
        self.assertEqual(detect_market("BTC-USD"), "crypto")
        self.assertEqual(detect_market("USDINR=X"), "forex")
        self.assertEqual(detect_market("TSLA"), "us")

    def test_us_session_and_dst(self):
        us = get_profile("us")
        # Winter: 14:30 UTC = 09:30 EST
        st = session_state(us, datetime(2026, 1, 15, 14, 30, tzinfo=timezone.utc))
        self.assertEqual(st["status"], "OPEN")
        self.assertEqual(st["local_time"], "2026-01-15T09:30:00-05:00")
        # Summer: 13:30 UTC = 09:30 EDT
        st = session_state(us, datetime(2026, 7, 15, 13, 30, tzinfo=timezone.utc))
        self.assertEqual(st["status"], "OPEN")
        self.assertEqual(st["local_time"], "2026-07-15T09:30:00-04:00")
        # 13:30 UTC in winter is 08:30 EST, before the open
        st = session_state(us, datetime(2026, 1, 15, 13, 30, tzinfo=timezone.utc))
        self.assertEqual(st["status"], "PRE_MARKET")
        # Holiday
        self.assertFalse(is_trading_day(us, date(2026, 12, 25)))
        self.assertFalse(is_trading_day(us, date(2026, 10, 18)))  # Sunday

    def test_india_session_has_no_dst(self):
        india = get_profile("india")
        st = session_state(india, datetime(2026, 7, 15, 3, 45, tzinfo=timezone.utc))
        self.assertEqual(st["status"], "OPEN")
        self.assertEqual(st["local_time"], "2026-07-15T09:15:00+05:30")
        st = session_state(india, datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(st["status"], "AFTER_HOURS")  # 15:30 IST
        st = session_state(india, datetime(2026, 1, 15, 3, 44, tzinfo=timezone.utc))
        self.assertEqual(st["status"], "PRE_MARKET")

    def test_crypto_and_forex_sessions(self):
        crypto = get_profile("crypto")
        self.assertTrue(session_state(crypto, datetime(2026, 10, 18, 3, 0, tzinfo=timezone.utc))["is_open"])
        forex = get_profile("forex")
        self.assertFalse(session_state(forex, datetime(2026, 10, 18, 3, 0, tzinfo=timezone.utc))["is_open"])
        self.assertTrue(session_state(forex, datetime(2026, 10, 19, 3, 0, tzinfo=timezone.utc))["is_open"])

    def test_currency_formatting_and_ticks(self):
        india = get_profile("india")
        us = get_profile("us")
        self.assertEqual(format_price(india, 2456.5), "\u20b92,456.50")
        self.assertEqual(format_price(us, 364.18), "$364.18")
        self.assertEqual(round_to_tick(india, 101.03), 101.05)
        self.assertEqual(round_to_tick(india, 101.02), 101.0)
        self.assertEqual(format_price(get_profile("forex"), 1.23456), "$1.2346")

    def test_quote_provenance_never_hides_staleness(self):
        india = get_profile("india")
        now = datetime(2026, 10, 19, 6, 5, tzinfo=timezone.utc)
        fresh = quote_provenance(india, "test", datetime(2026, 10, 19, 6, 0, tzinfo=timezone.utc), now)
        self.assertTrue(fresh["fresh"])
        self.assertEqual(fresh["status"], "FRESH")
        self.assertEqual(fresh["currency"], "INR")
        stale = quote_provenance(india, "test", datetime(2026, 10, 19, 4, 0, tzinfo=timezone.utc), now)
        self.assertFalse(stale["fresh"])
        self.assertEqual(stale["status"], "DATA_STALE")
        missing = quote_provenance(india, "test", None, now)
        self.assertEqual(missing["status"], "DATA_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
