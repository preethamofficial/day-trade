import datetime
import json
import os
import tempfile
import unittest

from _load import ROOT
from _sim_helpers import stop_day, target_day
from trader_core import config, groww, simulator, workflow, workspace
from trader_core.india_v3 import load_plan, validate_plan
from trader_core.workflow import Pipeline, STAGES, WorkflowError


class PipelineTests(unittest.TestCase):
    def test_all_stages_pass_allows_preview_only(self):
        p = Pipeline("RELIANCE.NS", "india")
        for stage in STAGES:
            p.record(stage, "PASS", {"symbol": "RELIANCE.NS", "run_id": "run-1",
                                     "artifact_id": "a-%s" % stage})
        res = p.order_preparation_allowed()
        self.assertTrue(res["preview_allowed"])
        self.assertFalse(res["live_order_allowed"])
        self.assertFalse(res["blocked"])
        self.assertTrue(res["checks"]["all_stages_passed"])
        self.assertTrue(res["checks"]["risk_passed"])
        self.assertFalse(res["checks"]["user_confirmed_this_order"])
        self.assertFalse(res["checks"]["broker_approval"])
        self.assertFalse(res["checks"]["live_execution_enabled"])
        self.assertEqual(res["symbol"], "RELIANCE.NS")
        self.assertEqual(len(res["links"]), len(STAGES))

    def test_failed_or_missing_stage_blocks(self):
        p = Pipeline("RELIANCE.NS", "india")
        for stage in STAGES[:-1]:
            p.record(stage, "PASS")
        p.record("broker", "BLOCK", reasons=["risk failed"])
        res = p.order_preparation_allowed()
        self.assertFalse(res["preview_allowed"])
        self.assertTrue(res["blocked"])
        self.assertFalse(res["live_order_allowed"])
        self.assertIn("failed stages: broker", res["reasons"])
        p2 = Pipeline("RELIANCE.NS", "india")
        p2.record("scanner", "PASS")
        res2 = p2.order_preparation_allowed()
        self.assertFalse(res2["preview_allowed"])
        self.assertTrue(any("missing stages" in r for r in res2["reasons"]))
        p3 = Pipeline("RELIANCE.NS", "india")
        for stage in STAGES:
            p3.record(stage, "PASS")
        p3.record("risk", "BLOCK")
        res3 = p3.order_preparation_allowed()
        self.assertFalse(res3["preview_allowed"])
        self.assertFalse(res3["checks"]["risk_passed"])
        self.assertIn("risk stage did not pass", res3["reasons"])

    def test_unknown_stage_and_symbol_mismatch(self):
        p = Pipeline("RELIANCE.NS", "india")
        with self.assertRaises(WorkflowError):
            p.record("unknown", "PASS")
        with self.assertRaises(WorkflowError):
            p.record("scanner", "PASS", {"symbol": "TCS.NS"})

    def test_save_artifact_is_a_valid_envelope(self):
        p = Pipeline("RELIANCE.NS", "india")
        p.record("scanner", "PASS")
        d = tempfile.mkdtemp()
        path = os.path.join(d, "workflow.json")
        env = p.save_artifact(path)
        self.assertEqual(env["artifact_type"], "workflow_state")
        self.assertEqual(env["market"], "india")
        loaded = workspace.read_artifact(path, expected_type="workflow_state")
        self.assertEqual(loaded["payload"]["stages"]["scanner"]["status"], "PASS")
        self.assertFalse(loaded["payload"]["order_preparation"]["live_order_allowed"])


class AcceptanceTests(unittest.TestCase):
    def test_paper_is_default_and_live_orders_blocked_end_to_end(self):
        clean, _ = config.validate_config({"market": "india", "budget": 5000})
        self.assertTrue(clean["paper"])
        self.assertFalse(clean["allow_options"])
        self.assertFalse(clean["allow_margin"])
        self.assertFalse(clean["allow_short"])
        # ambiguous paper values resolve to paper
        self.assertTrue(config.validate_config({"paper": "no"})[0]["paper"])
        self.assertTrue(config.effective_paper({"paper": "false"}))
        self.assertFalse(config.effective_paper({"paper": False}))

        day = datetime.date(2026, 10, 19)
        cfg = {
            "market": "india", "starting_cash": 5000.0, "fee_bps": 0.0, "slippage_bps": 0.0,
            "position_pct": 25.0, "stop_pct": 1.0, "target_r": 2.0, "breakout_lookback": 2,
            "max_holding_bars": 10, "max_concurrent_positions": 10, "max_trades_per_day": 10,
            "max_daily_loss_pct": 50.0, "max_daily_drawdown_pct": 50.0,
            "cooldown_bars_after_loss": 0, "eod_flat_time": "15:15", "lot_size": 1,
            "min_price": 1.0, "partial_fill_ratio": 1.0, "reject_symbols": [],
            "max_data_age_seconds": 0, "kill_switch": False,
            "max_per_slot": 500.0, "max_slots": 10, "max_daily_loss": 1000.0,
            "min_equity_kill_switch": 4000.0, "charge_model": "india_intraday",
        }
        res = simulator.StrategyEngine(cfg).run(
            {"RELIANCE.NS": target_day(day), "TCS.NS": stop_day(day)})
        self.assertIn("PAPER", res["mode"])
        self.assertTrue(res["reconciliation"]["reconciled"])
        self.assertIn("Simulation", res["disclaimer"])
        # every simulated order is PAPER; no live order attribute exists
        self.assertTrue(all(o["mode"] == "PAPER" for o in res["orders"]))
        broker = simulator.PaperBroker(5000.0)
        self.assertFalse(hasattr(broker, "place_order"))

        # Groww preview never sends and keeps all gates closed
        preview = groww.build_order_preview("RELIANCE", "NSE", "CASH", "MIS", "LIMIT",
                                            "BUY", 4, price=100.0, planned_stop=80.0)
        self.assertFalse(preview["sent"])
        self.assertFalse(any(preview["gates"].values()))
        client = groww.GrowwReadOnlyClient(access_token="test-token",
                                           transport=lambda *a, **k: (200, "{}"))
        with self.assertRaises(groww.GrowwBlockedError):
            client.place_order()

        # Version 3 plan + guards stay within the stated caps
        plan, _ = load_plan(os.path.join(ROOT, "trader-budget", "config.india.v3.example.json"))
        self.assertLessEqual(plan["max_capital_inr"], 5000)
        self.assertLessEqual(plan["max_slots"], 10)
        self.assertLessEqual(plan["max_per_slot_inr"], 500)
        self.assertLessEqual(plan["stop_loss_pct"], 20)
        self.assertLessEqual(plan["daily_loss_limit_inr"], 1000)
        self.assertGreaterEqual(plan["kill_switch_equity_inr"], 4000)

    def test_workspace_init_and_envelope_roundtrip(self):
        d = tempfile.mkdtemp()
        root = os.path.join(d, "trader")
        made = workspace.init_workspace(root)
        for name in workspace.WORKSPACE_DIRS:
            self.assertTrue(os.path.isdir(made[name]), name)
        env = workspace.build_envelope("plan", "RELIANCE.NS", "india", "local",
                                       {"paper": True}, timezone_name="Asia/Kolkata")
        path = os.path.join(root, "plans", "plan.json")
        workspace.atomic_write_json(path, env)
        loaded = workspace.read_artifact(path, expected_type="plan")
        self.assertEqual(loaded["symbol"], "RELIANCE.NS")
        self.assertEqual(loaded["payload"]["paper"], True)
        safe = workspace.redact_secrets({"access_token": "abc", "text": "Bearer xyz"})
        self.assertEqual(safe["access_token"], "***REDACTED***")
        self.assertNotIn("xyz", safe["text"])
        self.assertNotIn("topsecret", workspace.redact_secrets("api_key=topsecret"))

    def test_manifest_lists_thirteen_skills(self):
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as fh:
            plugin = json.load(fh)
        self.assertEqual(plugin["skills"], "./")
        folders = sorted(d for d in os.listdir(ROOT)
                         if os.path.isfile(os.path.join(ROOT, d, "SKILL.md")))
        self.assertEqual(len(folders), 13)
        self.assertIn("trader-simulator", folders)
        self.assertIn("trader-groww", folders)


if __name__ == "__main__":
    unittest.main()
