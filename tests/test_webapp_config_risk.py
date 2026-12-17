"""Configuration validation, risk limits, position sizing and audit trail tests."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from _webapp_helpers import (
    FakeMarketProvider, ist_dt, make_app, register, scan_ready_provider, seed_connected_broker,
)
from backend.database.models import ConfigAudit, RiskEvent, User
from backend.portfolio.service import account_state, get_preference
from backend.risk.service import build_plan, validate_new_entry


class ConfigAndRiskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.now_ref = [ist_dt(datetime(2026, 12, 17), "10:30").astimezone(timezone.utc)]
        self.provider = FakeMarketProvider(clock=lambda: self.now_ref[0])

    def tearDown(self):
        self.tmp.cleanup()

    def _app(self, provider=None):
        return make_app(self.dir, self.now_ref, provider or self.provider)

    def test_default_config_and_hard_limits_are_returned(self):
        app, _settings, _db = self._app()
        with TestClient(app) as client:
            register(client)
            r = client.get("/api/config")
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            cfg = body["config"]
            self.assertEqual(cfg["max_capital_inr"], 5000.0)
            self.assertEqual(cfg["max_slots"], 10)
            self.assertEqual(cfg["max_per_slot_inr"], 500.0)
            self.assertEqual(cfg["stop_loss_pct"], 20.0)
            self.assertEqual(cfg["daily_loss_limit_inr"], 1000.0)
            self.assertEqual(cfg["kill_switch_equity_inr"], 4000.0)
            self.assertTrue(body["paper"])
            self.assertFalse(body["live_execution_enabled"])
            self.assertFalse(cfg["allow_leverage"])
            self.assertFalse(cfg["allow_fno"])
            self.assertFalse(cfg["allow_short"])
            self.assertEqual(body["hard_limits"]["max_capital_inr"]["max"], 5000.0)
            self.assertEqual(body["supported_modes"], ["analysis", "approval", "automation"])

    def test_config_cannot_exceed_version3_policy(self):
        app, _settings, _db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            cases = [
                ({"max_capital_inr": 6000}, "CONFIG_INVALID"),
                ({"max_slots": 11}, "CONFIG_INVALID"),
                ({"max_per_slot_inr": 600}, "CONFIG_INVALID"),
                ({"stop_loss_pct": 25}, "CONFIG_INVALID"),
                ({"daily_loss_limit_inr": 1500}, "CONFIG_INVALID"),
                ({"take_profit_pct": 30}, "CONFIG_INVALID"),
                ({"max_drawdown_pct": 25}, "CONFIG_INVALID"),
                ({"max_holding_minutes": 500}, "CONFIG_INVALID"),
                ({"max_orders_per_day": 50}, "CONFIG_INVALID"),
                ({"allow_leverage": True}, "CONFIG_VIOLATES_RISK_POLICY"),
                ({"allow_fno": True}, "CONFIG_VIOLATES_RISK_POLICY"),
                ({"allow_short": True}, "CONFIG_VIOLATES_RISK_POLICY"),
                ({"forced_trades": True}, "CONFIG_VIOLATES_RISK_POLICY"),
                ({"trading_style": "options_scalping"}, "CONFIG_INVALID"),
                ({"trading_start": "09:00"}, "CONFIG_INVALID"),
                ({"trading_end": "16:00"}, "CONFIG_INVALID"),
                ({"max_capital_inr": 4500, "max_exposure_inr": 4500, "max_drawdown_pct": 20},
                 "CONFIG_VIOLATES_RISK_POLICY"),
            ]
            for body, code in cases:
                r = client.put("/api/config", json=body, headers=headers)
                self.assertEqual(r.status_code, 422, (body, r.text))
                self.assertEqual(r.json()["error"]["code"], code, (body, r.text))
            # No rejected update changed the stored configuration.
            cfg = client.get("/api/config").json()
            self.assertEqual(cfg["config"]["max_capital_inr"], 5000.0)
            self.assertEqual(cfg["config_version"], 1)

    def test_stricter_config_updates_version_and_audit_trail(self):
        app, _settings, _db = self._app()
        with TestClient(app) as client:
            headers = register(client)
            body = {
                "max_capital_inr": 4500, "max_slots": 5, "max_per_slot_inr": 400,
                "max_trades_per_day": 4, "max_orders_per_day": 8, "stop_loss_pct": 10,
                "take_profit_pct": 2.5, "daily_loss_limit_inr": 500, "max_drawdown_pct": 10,
                "max_exposure_inr": 4000,
                "max_holding_minutes": 60, "min_reward_risk": 1.5, "mode": "approval",
                "selected_broker": "groww",
            }
            r = client.put("/api/config", json=body, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            out = r.json()
            self.assertTrue(out["changed"])
            self.assertEqual(out["config_version"], 2)
            self.assertEqual(out["config"]["max_capital_inr"], 4500.0)
            self.assertEqual(out["config"]["kill_switch_equity_inr"], 4050.0)
            self.assertEqual(out["mode"], "approval")
            self.assertEqual(out["selected_broker"], "groww")
            # A second identical update reports no change and does not bump the version.
            r = client.put("/api/config", json=body, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertFalse(r.json()["changed"])
            self.assertEqual(r.json()["config_version"], 2)
            audit = client.get("/api/config/audit").json()["items"]
            self.assertEqual(len(audit), 1)
            self.assertEqual(audit[0]["version"], 2)
            self.assertTrue(any("max_capital_inr" in s for s in audit[0]["summary"]))
            self.assertEqual(audit[0]["before"]["config"]["max_capital_inr"], 5000.0)
            self.assertEqual(audit[0]["after"]["config"]["max_capital_inr"], 4500.0)
            full = client.get("/api/audit")
            self.assertEqual(full.status_code, 200)
            self.assertTrue(any(a["action"] == "config.updated" for a in full.json()["audit"]))

    def test_risk_rejects_stale_emergency_bad_stop_and_bad_quantity(self):
        app, settings, db = self._app()
        with TestClient(app) as client:
            register(client)
            with db.session() as s:
                user = s.scalar(select(User))
                pref = get_preference(s, user.id)
                state = account_state(s, user.id, settings, pref)
                config = state["config"]
                ok = validate_new_entry(s, user.id, config, state, "RELIANCE", 2, 100.0, 98.0, 105.0,
                                        orders_today=0, trades_today=0)
                self.assertTrue(ok["allowed"], ok)
                self.assertEqual(ok["checks"]["reward_risk"], 2.5)
                self.assertLessEqual(ok["checks"]["slot_outlay_inr"], 500.0)
                bad_stop = validate_new_entry(s, user.id, config, state, "RELIANCE", 2, 100.0, 70.0, 110.0)
                self.assertFalse(bad_stop["allowed"])
                self.assertIn("STOP_WIDER_THAN_POLICY", bad_stop["reasons"])
                low_rr = validate_new_entry(s, user.id, config, state, "RELIANCE", 2, 100.0, 99.0, 100.5)
                self.assertIn("REWARD_RISK_TOO_LOW", low_rr["reasons"])
                stale = validate_new_entry(s, user.id, config, state, "RELIANCE", 2, 100.0, 98.0, 105.0,
                                           data_fresh=False)
                self.assertIn("DATA_STALE", stale["reasons"])
                emergency = validate_new_entry(s, user.id, config, state, "RELIANCE", 2, 100.0, 98.0, 105.0,
                                               emergency_stop=True)
                self.assertIn("EMERGENCY_STOP", emergency["reasons"])
                closed = validate_new_entry(s, user.id, config, state, "RELIANCE", 2, 100.0, 98.0, 105.0,
                                            market_open=False)
                self.assertIn("MARKET_CLOSED", closed["reasons"])
                too_many = validate_new_entry(s, user.id, config, state, "RELIANCE", 20, 100.0, 98.0, 105.0)
                self.assertIn("QUANTITY_EXCEEDS_SLOT_CAP", too_many["reasons"])
                bad_qty = validate_new_entry(s, user.id, config, state, "RELIANCE", 0, 100.0, 98.0, 105.0)
                self.assertIn("INVALID_QUANTITY", bad_qty["reasons"])
                s.flush()
                events = s.scalars(select(RiskEvent)).all()
                self.assertTrue(len(events) >= 5)

    def test_position_sizing_respects_slot_cap_and_charges(self):
        now_ref = self.now_ref
        provider = scan_ready_provider(now_ref)
        app, _settings, db = self._app(provider)
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(db, app.state.settings, 1, "groww", now_ref[0])
            self.assertEqual(client.put("/api/config", json={"mode": "analysis"}, headers=headers).status_code, 200)
            r = client.post("/api/engine/scan", headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            payload = r.json()["analysis"]["payload"]
            self.assertEqual(payload["eligible_count"], 3)
            for opp in payload["opportunities"]:
                proposed = opp["proposed"]
                self.assertGreater(proposed["qty"], 0)
                self.assertLessEqual(proposed["total_outlay_inr"], 500.0)
                self.assertLessEqual(proposed["entry_price"] - proposed["stop_loss"],
                                     0.2 * proposed["entry_price"] + 0.02)
                self.assertGreater(proposed["take_profit"], proposed["entry_price"])
                self.assertGreaterEqual(proposed["risk_reward"], 1.0)
                self.assertGreater(proposed["estimated_charges_inr"], 0.0)
                self.assertTrue(opp["reasons"])
                self.assertIn("indicators", opp)
            self.assertEqual(r.json()["proposals"], [])
            self.assertEqual(payload["rejected_count"], 0)

    def test_capital_change_blocked_with_open_position(self):
        now_ref = self.now_ref
        provider = scan_ready_provider(now_ref)
        app, _settings, _db = self._app(provider)
        with TestClient(app) as client:
            headers = register(client)
            seed_connected_broker(_db, app.state.settings, 1, "groww", now_ref[0])
            client.put("/api/config", json={"mode": "approval"}, headers=headers)
            r = client.post("/api/engine/scan", headers=headers)
            pid = r.json()["proposals"][0]["id"]
            r = client.post("/api/proposals/%d/approve" % pid, headers=headers)
            self.assertEqual(r.status_code, 200, r.text)
            r = client.put("/api/config", json={"max_capital_inr": 4500, "max_exposure_inr": 4500,
                                                 "max_drawdown_pct": 10}, headers=headers)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertEqual(r.json()["error"]["code"], "CAPITAL_CHANGE_BLOCKED")


if __name__ == "__main__":
    unittest.main()
