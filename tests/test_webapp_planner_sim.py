"""Tests for the trade plan estimator and practice simulator automation."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from _webapp_helpers import register
from backend.app import create_app
from backend.config.settings import Settings
from backend.database.db import Database


class PlannerAndSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        # Simulator mode must work at any clock time, not only during NSE hours.
        self.now_ref = [datetime.now(timezone.utc)]

    def _client(self, simulate: bool = False, **config):
        settings = Settings.from_env(data_dir=self.dir, rate_limit_enabled=False,
                                     universe_scan_limit=3, now_fn=lambda: self.now_ref[0],
                                     automation_loop_enabled=False)
        db = Database(settings.effective_database_url)
        app = create_app(settings=settings, database=db, market_factory=None)
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        headers = register(client)
        if simulate:
            body = {"simulation_mode": True}
            body.update(config)
            r = client.put("/api/config", json=body, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
        return settings, db, client, headers

    def test_plan_estimate_returns_scenarios_and_charges(self):
        settings, db, client, headers = self._client()
        body = {"trades_per_day": 4, "per_trade_inr": 400, "stop_loss_pct": 2.0,
                "take_profit_pct": 5.0, "win_rate_pct": 50, "slippage_bps": 5}
        r = client.post("/api/plan/estimate", json=body, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        per = data["per_trade"]
        totals = data["totals"]
        self.assertLessEqual(per["invest_value_inr"], 400)
        self.assertGreater(per["estimated_charges_if_target_inr"], 0)
        self.assertGreater(per["net_profit_if_target_inr"], 0)
        self.assertGreater(per["net_loss_if_stop_inr"], 0)
        self.assertGreater(per["reward_risk_after_charges"], 0)
        self.assertEqual(totals["trades"], 4)
        self.assertEqual(totals["total_budget_inr"], 1600)
        self.assertLessEqual(totals["total_outlay_inr"], 1600)
        self.assertEqual(totals["total_outlay_inr"], round(per["total_outlay_inr"] * 4, 2))
        self.assertLessEqual(per["total_outlay_inr"], 400)
        self.assertIn("meets_min_reward_risk", per)
        self.assertIn("worst_case_loss_cap_inr", totals)
        by_key = {s["key"]: s for s in data["scenarios"]}
        self.assertGreater(by_key["best"]["net_pnl_inr"], by_key["expected"]["net_pnl_inr"])
        self.assertGreater(by_key["expected"]["net_pnl_inr"], by_key["worst"]["net_pnl_inr"])
        self.assertEqual(by_key["worst"]["net_pnl_inr"], -totals["max_loss_allowed_today_inr"])

    def test_plan_estimate_rejects_values_outside_policy(self):
        settings, db, client, headers = self._client()
        for body in ({"per_trade_inr": 600}, {"stop_loss_pct": 30}, {"trades_per_day": 25},
                     {"per_trade_inr": 10}, {"daily_loss_limit_inr": 5000}):
            r = client.post("/api/plan/estimate", json=body, headers=headers)
            self.assertEqual(r.status_code, 422, (body, r.text))
            self.assertEqual(r.json()["error"]["code"], "PLAN_INVALID")

    def test_simulator_mode_runs_automation_without_broker_or_market_hours(self):
        settings, db, client, headers = self._client(simulate=True, mode="automation",
                                                     take_profit_pct=2.0, stop_loss_pct=3.0,
                                                     max_trades_per_day=2)
        r = client.post("/api/sessions/authorize", json={
            "typed_yes": "yes", "broker": "simulator", "duration_minutes": 30,
            "max_trades_per_day": 2,
        }, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        session = r.json()["session"]
        self.assertEqual(session["broker"], "simulator")
        self.assertTrue(session["paper"])

        r = client.post("/api/engine/tick", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        tick = r.json()
        self.assertEqual(tick["status"], "ok")
        scan = tick["scan"]
        self.assertEqual(scan["analysis"]["data_source"], "simulator")
        self.assertGreaterEqual(scan["auto_executed"], 1, tick)
        self.assertGreater(len(scan["orders"]), 0)
        order = scan["orders"][0]
        self.assertEqual(order["mode"], "paper")
        self.assertEqual(order["status"], "filled")

        dash = client.get("/api/dashboard").json()
        self.assertGreaterEqual(dash["portfolio"]["open_positions_count"], 1)
        self.assertEqual(dash["engine"]["data_source"], "simulator")
        self.assertTrue(dash["engine"]["broker_connected"])
        self.assertTrue(dash["engine"]["simulation_mode"])

    def test_simulator_monitor_closes_position_on_target_or_stop(self):
        settings, db, client, headers = self._client(simulate=True, mode="automation",
                                                     take_profit_pct=1.0, stop_loss_pct=2.0)
        r = client.post("/api/sessions/authorize", json={
            "typed_yes": "yes", "broker": "simulator", "duration_minutes": 30,
            "max_trades_per_day": 1,
        }, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        r = client.post("/api/engine/tick", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreaterEqual(r.json()["scan"]["auto_executed"], 1)

        closed = False
        for _ in range(80):
            # Advance the simulated clock by 3 seconds and re-evaluate exits.
            self.now_ref[0] = self.now_ref[0] + timedelta(seconds=3)
            m = client.post("/api/engine/monitor", headers=headers)
            self.assertEqual(m.status_code, 200, m.text)
            body = m.json()
            if body["orders"]:
                closed = True
                break
        self.assertTrue(closed, "Expected a stop or target exit within the simulated price wave")
        dash = client.get("/api/dashboard").json()
        self.assertEqual(dash["portfolio"]["open_positions_count"], 0)

    def test_simulator_broker_requires_simulation_mode(self):
        settings, db, client, headers = self._client()
        r = client.put("/api/config", json={"mode": "automation"}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        r = client.post("/api/sessions/authorize", json={
            "typed_yes": "yes", "broker": "simulator", "duration_minutes": 30,
        }, headers=headers)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"]["code"], "SIMULATION_NOT_ENABLED")

    def test_toggling_simulation_mode_revokes_active_session(self):
        settings, db, client, headers = self._client(simulate=True, mode="automation")
        r = client.post("/api/sessions/authorize", json={
            "typed_yes": "yes", "broker": "simulator", "duration_minutes": 30,
        }, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        r = client.put("/api/config", json={"simulation_mode": False}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        sessions = client.get("/api/sessions").json()["sessions"]
        self.assertEqual(sessions[0]["status"], "revoked")


if __name__ == "__main__":
    unittest.main()
