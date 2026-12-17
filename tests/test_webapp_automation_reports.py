"""Automation sessions, expiry, restart disarm, emergency stop and daily reports."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from _webapp_helpers import (
    FakeMarketProvider, ist_dt, make_app, register, scan_ready_provider, seed_connected_broker,
)
from backend.database.models import PaperAccount, TradingSession


class AutomationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.provider = scan_ready_provider(self.now_ref)

    def _app(self, provider=None):
        return make_app(self.dir, self.now_ref, provider or self.provider)

    def _automation_client(self, **config):
        app, settings, db = self._app()
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        headers = register(client)
        seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
        body = {"mode": "automation"}
        body.update(config)
        r = client.put("/api/config", json=body, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return app, settings, db, client, headers

    def test_session_requires_explicit_yes_and_bounded_limits(self):
        app, settings, db, client, headers = self._automation_client()
        body = {"typed_yes": "no", "broker": "groww", "duration_minutes": 30}
        r = client.post("/api/sessions/authorize", json=body, headers=headers)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["error"]["code"], "EXPLICIT_YES_REQUIRED")
        body["typed_yes"] = "yes"
        body["broker"] = "angel_one"
        r = client.post("/api/sessions/authorize", json=body, headers=headers)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"]["code"], "BROKER_NOT_CONNECTED")
        body.update({"broker": "groww", "duration_minutes": 30, "max_capital_inr": 2000,
                     "max_loss_inr": 300, "max_trades_per_day": 1, "symbols": ["RELIANCE"]})
        r = client.post("/api/sessions/authorize", json=body, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        session = r.json()["session"]
        self.assertEqual(session["status"], "active")
        self.assertEqual(session["broker"], "groww")
        self.assertTrue(session["paper"])
        self.assertFalse(session["live_execution_enabled"])
        self.assertEqual(session["limits"]["max_capital_inr"], 2000.0)
        self.assertEqual(session["limits"]["max_trades_per_day"], 1)
        self.assertEqual(session["limits"]["explicit_yes"], True)
        # Too-wide session limits are rejected.
        for field, value in (("max_capital_inr", 9000), ("max_loss_inr", 5000),
                             ("duration_minutes", 500), ("max_trades_per_day", 50)):
            bad = dict(body)
            bad[field] = value
            r = client.post("/api/sessions/authorize", json=bad, headers=headers)
            self.assertIn(r.status_code, (409, 422), (field, r.text))

    def test_tick_auto_executes_within_session_and_respects_trade_limit(self):
        app, settings, db, client, headers = self._automation_client()
        body = {"typed_yes": "yes", "broker": "groww", "duration_minutes": 30,
                "max_trades_per_day": 1}
        r = client.post("/api/sessions/authorize", json=body, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        session_id = r.json()["session"]["id"]
        r = client.post("/api/engine/tick", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual(out["status"], "ok", out)
        filled = [o for o in out["scan"]["orders"] if o["status"] == "filled"]
        self.assertEqual(len(filled), 1)
        self.assertEqual(filled[0]["mode"], "paper")
        blocked = [p for p in out["scan"]["proposals"] if p["status"] == "blocked"]
        self.assertTrue(blocked)
        self.assertTrue(any("SESSION_MAX_TRADES" in (p["reason"] or "") for p in blocked))
        # A second tick with open positions and an exhausted session creates no new orders.
        r2 = client.post("/api/engine/tick", headers=headers)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.json()["scan"]["orders"], [])
        orders = client.get("/api/orders").json()["orders"]
        self.assertEqual(len(orders), 1)
        sessions = client.get("/api/sessions").json()["sessions"]
        self.assertTrue(any(s["id"] == session_id for s in sessions))
        self.assertEqual(client.get("/api/engine/status").json()["state"], "automation_active")

    def test_session_expires_and_blocks_automation(self):
        app, settings, db, client, headers = self._automation_client()
        body = {"typed_yes": "yes", "broker": "groww", "duration_minutes": 30}
        r = client.post("/api/sessions/authorize", json=body, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        session_id = r.json()["session"]["id"]
        self.now_ref[0] = self.now_ref[0] + timedelta(minutes=31)
        r = client.post("/api/engine/tick", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "no_session")
        rows = client.get("/api/sessions").json()["sessions"]
        row = [s for s in rows if s["id"] == session_id][0]
        self.assertEqual(row["status"], "expired")
        self.assertEqual(row["stop_reason"], "SESSION_EXPIRED")
        self.assertEqual(client.get("/api/orders").json()["orders"], [])
        self.assertEqual(client.get("/api/engine/status").json()["active_session"], None)

    def test_revoke_and_mode_change_stop_automation(self):
        app, settings, db, client, headers = self._automation_client()
        body = {"typed_yes": "yes", "broker": "groww", "duration_minutes": 30}
        r = client.post("/api/sessions/authorize", json=body, headers=headers)
        sid = r.json()["session"]["id"]
        r = client.post("/api/sessions/%d/revoke" % sid, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["session"]["status"], "revoked")
        self.assertEqual(r.json()["session"]["stop_reason"], "USER_REVOKED")
        # New session, then switch mode away from automation: the session is revoked.
        r = client.post("/api/sessions/authorize", json=body, headers=headers)
        sid2 = r.json()["session"]["id"]
        r = client.put("/api/config", json={"mode": "approval"}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        sessions = client.get("/api/sessions").json()["sessions"]
        row = [s for s in sessions if s["id"] == sid2][0]
        self.assertEqual(row["status"], "revoked")
        self.assertEqual(row["stop_reason"], "MODE_CHANGED")

    def test_restart_disarms_active_session(self):
        app, settings, db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, settings, 1, "groww", self.now_ref[0])
            client.put("/api/config", json={"mode": "automation"}, headers=headers)
            r = client.post("/api/sessions/authorize", headers=headers, json={
                "typed_yes": "yes", "broker": "groww", "duration_minutes": 30})
            self.assertEqual(r.status_code, 200, r.text)
            sid = r.json()["session"]["id"]
        # Simulate a restart: a new app on the same data directory.
        app2, settings2, db2 = self._app()
        with TestClient(app2) as client2:
            self.assertEqual(app2.state.disarmed_sessions, 1)
            with db2.session() as s:
                row = s.get(TradingSession, sid)
                self.assertEqual(row.status, "revoked")
                self.assertEqual(row.stop_reason, "APP_RESTART")
            headers2 = {"X-CSRF-Token": client2.post(
                "/api/auth/login", json={"email": "trader@example.com",
                                         "password": "StrongPass123!"}).json()["csrf_token"]}
            r = client2.post("/api/engine/tick", headers=headers2)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["status"], "no_session")
            status = client2.get("/api/engine/status").json()
            self.assertEqual(status["state"], "awaiting_session")
            self.assertFalse(status["emergency_stop"])

    def test_emergency_stop_blocks_orders_expires_proposals_and_requires_reset(self):
        app, settings, db, client, headers = self._automation_client()
        body = {"typed_yes": "yes", "broker": "groww", "duration_minutes": 30}
        self.assertEqual(client.post("/api/sessions/authorize", json=body, headers=headers).status_code, 200)
        r = client.post("/api/engine/scan", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        r = client.post("/api/engine/emergency-stop", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        stop = r.json()
        self.assertTrue(stop["emergency_stop"])
        self.assertFalse(stop["new_orders_allowed"])
        self.assertGreaterEqual(stop["sessions_revoked"], 1)
        self.assertEqual(stop["engine"]["state"], "emergency_stop")
        self.assertTrue(stop["engine"]["emergency_stop"])
        sessions = client.get("/api/sessions").json()["sessions"]
        self.assertTrue(any(s["stop_reason"] == "EMERGENCY_STOP" for s in sessions))
        # Approval and automation remain blocked.
        r = client.post("/api/engine/tick", headers=headers)
        self.assertEqual(r.json()["status"], "emergency_stop")
        r = client.post("/api/engine/scan", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("EMERGENCY_STOP", r.json()["global_blocks"])
        self.assertEqual(r.json()["proposals"], [])
        r = client.post("/api/engine/reset-emergency-stop", json={"confirm": "reset"}, headers=headers)
        self.assertEqual(r.status_code, 422, r.text)
        r = client.post("/api/engine/reset-emergency-stop", json={"confirm": "RESET"}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["emergency_stop"])
        self.assertFalse(r.json()["automation_active"])
        status = client.get("/api/engine/status").json()
        self.assertEqual(status["state"], "awaiting_session")
        # Reset does not restore a revoked session.
        self.assertIsNone(status["active_session"])


class MonitoringAndReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.provider = scan_ready_provider(self.now_ref)
        self.app, self.settings, self.db = make_app(self.dir, self.now_ref, self.provider)
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.headers = register(self.client)
        seed_connected_broker(self.db, self.settings, 1, "groww", self.now_ref[0])
        r = self.client.put("/api/config", json={"mode": "approval"}, headers=self.headers)
        assert r.status_code == 200, r.text

    def _open_position(self):
        r = self.client.post("/api/engine/scan", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        prop = r.json()["proposals"][0]
        r = self.client.post("/api/proposals/%d/approve" % prop["id"], headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        return prop, r.json()["order"]

    def test_stop_loss_exit_proposal_approval_and_daily_report(self):
        prop, order = self._open_position()
        symbol = prop["symbol"]
        qty = order["filled_qty"]
        self.provider.quote_overrides[symbol] = {
            "symbol": symbol, "price": round(float(prop["stop_price"]) - 0.5, 2),
            "as_of": "2026-12-17T05:00:00Z", "fresh": True, "source": "fake_broker",
            "timestamp_from_broker": False,
        }
        r = self.client.post("/api/engine/monitor", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        mon = r.json()
        self.assertEqual(mon["signals"][0]["exit_reason"], "STOP_LOSS")
        self.assertEqual(len(mon["proposals"]), 1)
        exit_prop = mon["proposals"][0]
        self.assertEqual(exit_prop["side"], "SELL")
        self.assertEqual(exit_prop["qty"], qty)
        r = self.client.post("/api/proposals/%d/approve" % exit_prop["id"], headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        sell = r.json()["order"]
        self.assertEqual(sell["status"], "filled")
        self.assertEqual(sell["exit_reason"], "STOP_LOSS")
        port = self.client.get("/api/portfolio").json()
        self.assertEqual(port["positions"], [])
        self.assertEqual(len(port["closed_positions"]), 1)
        self.assertEqual(port["closed_positions"][0]["exit_reason"], "STOP_LOSS")
        self.assertLess(port["portfolio"]["realized_gross_today_inr"], 0.0)
        self.assertGreater(port["portfolio"]["charges_today_inr"], 0.0)

        r = self.client.post("/api/reports/generate", json={"date": "2026-12-17"}, headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        report = r.json()["report"]
        self.assertEqual(report["mode"], "PAPER")
        self.assertEqual(report["total_trades"], 1)
        self.assertEqual(report["losing_trades"], 1)
        self.assertEqual(report["successful_trades"], 0)
        self.assertLess(report["realized_gross_pnl_inr"], 0.0)
        self.assertEqual(report["unrealized_pnl_inr"], 0.0)
        self.assertGreater(report["estimated_charges_inr"], 0.0)
        self.assertIsNone(report["actual_charges_inr"])
        self.assertFalse(report["charges_actual_available"])
        self.assertEqual(report["charges_source"], "estimated_paper_simulator")
        self.assertAlmostEqual(report["net_pnl_inr"],
                               round(report["realized_gross_pnl_inr"] - report["charges_used_in_net_inr"], 2),
                               places=1)
        self.assertEqual(report["stop_loss_events"], 1)
        self.assertIn("simulated", report["disclaimer"].lower())
        self.assertEqual(report["ai_decision_summary"]["analyses_run"], 1)
        self.assertEqual(len(report["executions"]), 2)
        listed = self.client.get("/api/reports").json()["reports"]
        self.assertEqual(listed[0]["date"], "2026-12-17")
        fetched = self.client.get("/api/reports/2026-12-17")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["report"]["report_type"], "webapp_daily_report")
        # Future and missing reports are handled.
        r = self.client.post("/api/reports/generate", json={"date": "2026-12-18"}, headers=self.headers)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.client.get("/api/reports/2026-12-16").status_code, 404)

    def test_take_profit_exit_signal_and_unrealized_report(self):
        prop, order = self._open_position()
        symbol = prop["symbol"]
        target = float(prop["target_price"])
        self.provider.quote_overrides[symbol] = {
            "symbol": symbol, "price": round(target + 0.5, 2),
            "as_of": "2026-12-17T05:00:00Z", "fresh": True, "source": "fake_broker",
            "timestamp_from_broker": False,
        }
        r = self.client.post("/api/engine/monitor", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        mon = r.json()
        self.assertEqual(mon["signals"][0]["exit_reason"], "TAKE_PROFIT")
        self.assertEqual(mon["proposals"][0]["exit_reason"], "TAKE_PROFIT")
        # Before approving the exit, the daily report shows unrealized profit and no realized trade.
        r = self.client.post("/api/reports/generate", json={}, headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        report = r.json()["report"]
        self.assertEqual(report["total_trades"], 0)
        self.assertGreater(report["unrealized_pnl_inr"], 0.0)
        self.assertEqual(report["realized_gross_pnl_inr"], 0.0)
        self.assertEqual(report["open_positions_count"], 1)
        self.assertEqual(report["exit_executions"], 0)

    def test_stale_quote_monitor_makes_no_exit_decision(self):
        prop, _order = self._open_position()
        symbol = prop["symbol"]
        self.provider.quote_overrides[symbol] = {
            "symbol": symbol, "price": round(float(prop["stop_price"]) - 1.0, 2),
            "as_of": "2026-12-17T04:00:00Z", "fresh": False, "source": "fake_broker",
            "timestamp_from_broker": False,
        }
        r = self.client.post("/api/engine/monitor", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        mon = r.json()
        self.assertEqual(mon["signals"], [])
        self.assertEqual(mon["proposals"], [])
        self.assertEqual(mon["orders"], [])
        self.assertTrue(self.client.get("/api/positions" if False else "/api/portfolio").json()["positions"])

    def test_monitor_quote_failure_returns_safe_error(self):
        prop, _order = self._open_position()
        self.provider.quote_overrides[prop["symbol"]] = BrokerError("provider down", "BROKER_NETWORK")
        r = self.client.post("/api/engine/monitor", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        mon = r.json()
        self.assertTrue(mon["error"])
        self.assertEqual(mon["proposals"], [])
        self.assertEqual(mon["orders"], [])

    def test_daily_loss_and_kill_switch_flags_block_new_entries(self):
        # Reading the portfolio creates the paper account for this fresh user.
        self.assertEqual(self.client.get("/api/portfolio").status_code, 200)
        with self.db.session() as s:
            account = s.scalar(select(PaperAccount))
            account.cash_inr = 3900.0
            account.day_start_equity_inr = 5000.0
            account.peak_equity_inr = 5000.0
            account.realized_gross_today_inr = -1100.0
        port = self.client.get("/api/portfolio").json()["portfolio"]
        self.assertEqual(port["equity_inr"], 3900.0)
        self.assertTrue(port["kill_switch_active"])
        self.assertTrue(port["daily_loss_breached"])
        self.assertFalse(port["new_entries_allowed"])
        r = self.client.post("/api/engine/scan", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("KILL_SWITCH_EQUITY", r.json()["global_blocks"])
        self.assertIn("DAILY_LOSS_LIMIT", r.json()["global_blocks"])
        self.assertEqual(r.json()["proposals"], [])


from backend.errors import BrokerError  # noqa: E402


if __name__ == "__main__":
    unittest.main()
