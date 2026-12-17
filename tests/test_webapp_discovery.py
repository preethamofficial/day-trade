"""Stock discovery, stale data, explanations, duplicate prevention and failure tests."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from _webapp_helpers import (
    FakeMarketProvider, ist_dt, make_app, make_bars, register, scan_ready_provider,
    seed_connected_broker,
)
from backend.database.models import AiAnalysis, Position, RiskEvent


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]

    def tearDown(self):
        self.tmp.cleanup()

    def _setup(self, provider):
        app, settings, db = make_app(self.dir, self.now_ref, provider)
        return app, settings, db

    def test_analysis_only_scan_ranks_and_explains_without_orders(self):
        provider = scan_ready_provider(self.now_ref)
        app, settings, db = self._setup(provider)
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
            r = client.post("/api/engine/scan", headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            out = r.json()
            analysis = out["analysis"]
            self.assertEqual(analysis["status"], "analysis_only")
            self.assertEqual(analysis["mode"], "analysis")
            self.assertTrue(analysis["data_fresh"])
            self.assertTrue(analysis["market_open"])
            self.assertEqual(analysis["data_source"], "fake_broker")
            payload = analysis["payload"]
            self.assertEqual(payload["fetched"], 3)
            self.assertEqual(payload["eligible_count"], 3)
            scores = [o["score"] for o in payload["opportunities"]]
            self.assertEqual(scores, sorted(scores, reverse=True))
            for opp in payload["opportunities"]:
                self.assertTrue(opp["selected_for_proposal"])
                self.assertEqual(opp["signal"], "BUY_CANDIDATE")
                self.assertIn("rsi14", opp["indicators"])
                self.assertTrue(any("RSI" in line for line in opp["reasons"]))
                self.assertTrue(any("reward-to-risk" in line for line in opp["reasons"]))
            self.assertEqual(out["proposals"], [])
            self.assertEqual(out["orders"], [])
            self.assertEqual(client.get("/api/orders").json()["orders"], [])
            self.assertEqual(client.get("/api/portfolio").json()["positions"], [])

    def test_scan_in_approval_mode_creates_proposals_once(self):
        provider = scan_ready_provider(self.now_ref)
        app, settings, db = self._setup(provider)
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
            client.put("/api/config", json={"mode": "approval"}, headers=headers)
            r = client.post("/api/engine/scan", headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            props = r.json()["proposals"]
            self.assertEqual(len(props), 3)
            first = props[0]
            self.assertEqual(first["side"], "BUY")
            self.assertEqual(first["status"], "proposed")
            self.assertEqual(first["mode"], "approval")
            self.assertIn("indicators", first["explanation"])
            self.assertTrue(first["reason"].startswith("AI breakout candidate"))
            # A second scan must not create duplicate open proposals for the same symbols.
            r2 = client.post("/api/engine/scan", headers=headers)
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertEqual(r2.json()["proposals"], [])
            # Approve one, then a later scan can propose the remaining symbols, not the open position.
            r3 = client.post("/api/proposals/%d/approve" % first["id"], headers=headers)
            self.assertEqual(r3.status_code, 200, r3.text)
            r4 = client.post("/api/engine/scan", headers=headers)
            self.assertEqual(r4.status_code, 200, r4.text)
            symbols = [p["symbol"] for p in r4.json()["proposals"]]
            self.assertNotIn(first["symbol"], symbols)

    def test_stale_candles_and_insufficient_candles_are_rejected_with_reasons(self):
        # Build fresh bars for two symbols and too few bars for the third.
        fresh = make_bars(ist_dt(datetime(2026, 12, 17), "10:30"))
        provider = FakeMarketProvider(
            bars_by_symbol={"RELIANCE": fresh, "TCS": fresh[:20], "HDFCBANK": fresh},
            clock=lambda: self.now_ref[0], source="fake_broker", market_open=True,
        )
        app, settings, db = self._setup(provider)
        # A negative maximum age makes every fresh candle look stale.
        settings.max_candle_age_minutes = -1
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
            r = client.post("/api/engine/scan", headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            payload = r.json()["analysis"]["payload"]
            self.assertEqual(payload["eligible_count"], 0)
            rejected = {row["symbol"]: row for row in payload["rejected"]}
            self.assertIn("INCOMPLETE_DATA", rejected["TCS"]["reasons"])
            blocked = {row["symbol"]: row for row in payload["opportunities"]}
            self.assertIn("RELIANCE", blocked)
            for opp in blocked.values():
                self.assertFalse(opp["allowed"])
                self.assertIn("DATA_STALE", opp["blocking_reasons"])
                self.assertTrue(any("stale" in line.lower() for line in opp["blocking_explanation"]))
            self.assertEqual(payload["eligible_count"], 0)

    def test_all_symbol_fetch_failures_return_503_and_persist_risk_event(self):
        provider = scan_ready_provider(self.now_ref, fail_symbols=["RELIANCE", "TCS", "HDFCBANK"])
        app, settings, db = self._setup(provider)
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
            r = client.post("/api/engine/scan", headers=headers)
            self.assertEqual(r.status_code, 503, r.text)
            self.assertEqual(r.json()["error"]["code"], "DATA_UNAVAILABLE")
            with db.session() as s:
                rows = s.scalars(select(RiskEvent).where(RiskEvent.event_type == "data_unavailable")).all()
                self.assertTrue(rows)
                analyses = s.scalars(select(AiAnalysis)).all()
                self.assertTrue(analyses)
            self.assertEqual(client.get("/api/proposals").json()["proposals"], [])
            self.assertEqual(client.get("/api/orders").json()["orders"], [])

    def test_market_closed_blocks_entries_but_still_explains(self):
        provider = scan_ready_provider(self.now_ref, market_open=False)
        app, settings, db = self._setup(provider)
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
            client.put("/api/config", json={"mode": "approval"}, headers=headers)
            r = client.post("/api/engine/scan", headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            out = r.json()
            payload = out["analysis"]["payload"]
            self.assertIn("MARKET_CLOSED", payload["global_blocks"])
            self.assertEqual(payload["eligible_count"], 0)
            self.assertEqual(payload["signal_candidates"], 3)
            for opp in payload["opportunities"]:
                self.assertFalse(opp["allowed"])
                self.assertIn("MARKET_CLOSED", opp["blocking_reasons"])
                self.assertTrue(opp["blocking_explanation"])
            self.assertEqual(out["proposals"], [])

    def test_engine_error_state_is_committed(self):
        provider = scan_ready_provider(self.now_ref)
        app, settings, db = self._setup(provider)
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
            client.put("/api/config", json={"mode": "approval"}, headers=headers)
            r = client.post("/api/engine/scan", headers=headers)
            first = r.json()["proposals"][0]
            # Make the quote stale before approval.
            provider.stale_symbols.add(first["symbol"])
            r = client.post("/api/proposals/%d/approve" % first["id"], headers=headers)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertEqual(r.json()["error"]["code"], "DATA_STALE")
            props = client.get("/api/proposals").json()["proposals"]
            row = [p for p in props if p["id"] == first["id"]][0]
            self.assertEqual(row["status"], "blocked")
            self.assertIn("DATA_STALE", row["reason"])
            with db.session() as s:
                self.assertEqual(s.scalars(select(Position)).all(), [])


if __name__ == "__main__":
    unittest.main()
