import copy
import datetime
import json
import os
import tempfile
import unittest

from _load import ROOT
from _sim_helpers import breakout_day, ist_ts, stop_day, target_day
from trader_core import charges, india_v3, simulator
from trader_core.india_v3 import (
    IndiaV3Error, PortfolioGuard, SessionAuthorization, allocate_slot, authorize_session,
    daily_net_pnl_report, default_plan, load_plan, reconcile_executions, validate_plan,
)

PLAN_PATH = os.path.join(ROOT, "trader-budget", "config.india.v3.example.json")
V2_PATH = os.path.join(ROOT, "trader-budget", "config.india.example.json")


class ChargesTests(unittest.TestCase):
    def test_brokerage_and_tax_rates_intraday(self):
        self.assertAlmostEqual(charges.brokerage(500.0), 5.0)
        self.assertAlmostEqual(charges.brokerage(100000.0), 20.0)
        self.assertAlmostEqual(charges.brokerage(50.0), 1.25)
        self.assertEqual(charges.brokerage(0.0), 0.0)
        buy = charges.side_charges("buy", 500.0)
        self.assertAlmostEqual(buy["brokerage_inr"], 5.0)
        self.assertAlmostEqual(buy["stt_inr"], 0.0)
        self.assertAlmostEqual(buy["stamp_duty_inr"], 0.02)
        self.assertAlmostEqual(buy["gst_inr"], 0.90)
        self.assertAlmostEqual(buy["total_inr"], 5.93)
        self.assertAlmostEqual(buy["net_cash_flow_inr"], -505.93)
        sell = charges.side_charges("sell", 500.0)
        self.assertAlmostEqual(sell["stt_inr"], 0.13)
        self.assertAlmostEqual(sell["stamp_duty_inr"], 0.0)
        self.assertAlmostEqual(sell["total_inr"], 6.04)
        self.assertAlmostEqual(sell["net_cash_flow_inr"], 493.96)
        rt = charges.round_trip_charges(500.0, 500.0)
        self.assertAlmostEqual(rt["total_inr"], 11.97)
        self.assertEqual(rt["currency"], "INR")
        with self.assertRaises(ValueError):
            charges.side_charges("hold", 100.0)
        with self.assertRaises(ValueError):
            charges.side_charges("buy", 100.0, "FNO")

    def test_delivery_schedule_has_stt_both_sides_and_dp(self):
        buy = charges.side_charges("buy", 1000.0, "CNC")
        sell = charges.side_charges("sell", 1000.0, "CNC")
        self.assertAlmostEqual(buy["stt_inr"], 1.0)
        self.assertAlmostEqual(sell["stt_inr"], 1.0)
        self.assertGreater(sell["dp_inr"], 0.0)
        self.assertEqual(charges.charges_schedule()["currency"], "INR")


class PlanValidationTests(unittest.TestCase):
    def test_v3_example_is_valid_and_v2_file_is_unchanged(self):
        plan, warnings = load_plan(PLAN_PATH)
        self.assertEqual(plan["plan_version"], "3.0")
        self.assertEqual(plan["max_capital_inr"], 5000.0)
        self.assertEqual(plan["max_slots"], 10)
        self.assertEqual(plan["max_per_slot_inr"], 500.0)
        self.assertEqual(plan["stop_loss_pct"], 20.0)
        self.assertEqual(plan["daily_loss_limit_inr"], 1000.0)
        self.assertEqual(plan["kill_switch_equity_inr"], 4000.0)
        self.assertTrue(plan["include_charges_in_allocation"])
        self.assertTrue(plan["require_session_authorization"])
        self.assertTrue(plan["require_execution_reconciliation"])
        self.assertTrue(plan["paper"])
        for key in ("allow_leverage", "allow_fno", "allow_short", "allow_options",
                    "allow_margin", "forced_trades"):
            self.assertIs(plan[key], False, key)
        self.assertEqual(warnings, [])
        with open(V2_PATH, encoding="utf-8") as fh:
            v2 = json.load(fh)
        self.assertEqual(v2["budget"], 10000)
        self.assertNotIn("plan_version", v2)
        self.assertNotIn("max_slots", v2)

    def test_limits_cannot_be_relaxed(self):
        bad = [
            {"max_capital_inr": 5001},
            {"max_slots": 11},
            {"max_slots": 0},
            {"max_per_slot_inr": 501},
            {"stop_loss_pct": 25},
            {"daily_loss_limit_inr": 1001},
            {"kill_switch_equity_inr": 3999},
            {"allow_leverage": True},
            {"allow_fno": True},
            {"allow_short": True},
            {"allow_options": True},
            {"allow_margin": True},
            {"forced_trades": True},
            {"segment": "FNO"},
            {"exchange": "BSE"},
            {"broker": "alpaca"},
            {"product": "CNC"},
            {"include_charges_in_allocation": False},
            {"require_session_authorization": False},
            {"require_execution_reconciliation": False},
            {"plan_version": "2.0"},
            {"market": "us"},
            {"currency": "USD"},
            {"max_capital_inr": -1},
        ]
        for patch in bad:
            with self.assertRaises(IndiaV3Error, msg=str(patch)):
                validate_plan(patch)


class AllocationTests(unittest.TestCase):
    def test_slot_includes_brokerage_and_taxes(self):
        res = allocate_slot("RELIANCE.NS", 100.0, 5000.0, 5000.0, [], default_plan())
        self.assertTrue(res["allowed"])
        self.assertFalse(res["forced"])
        slot = res["slot"]
        self.assertEqual(slot["qty"], 4)  # 5 shares cost 500 plus charges > 500 cap
        self.assertEqual(slot["stop_price"], 80.0)
        self.assertEqual(slot["buy_value_inr"], 400.0)
        self.assertGreater(slot["buy_charges_inr"], 0)
        self.assertGreater(slot["reserved_sell_charges_inr"], 0)
        self.assertLessEqual(slot["total_outlay_inr"], 500.0)
        self.assertAlmostEqual(
            slot["total_outlay_inr"],
            round(slot["buy_value_inr"] + slot["buy_charges_inr"] + slot["reserved_sell_charges_inr"], 2))
        self.assertAlmostEqual(
            slot["planned_max_loss_inr"],
            round((100.0 - 80.0) * 4 + slot["buy_charges_inr"] + slot["reserved_sell_charges_inr"], 2))
        small = allocate_slot("RELIANCE.NS", 10.0, 5000.0, 5000.0, [], default_plan())
        self.assertTrue(small["allowed"])
        self.assertLessEqual(small["slot"]["total_outlay_inr"], 500.0)
        self.assertEqual(small["slot"]["stop_price"], 8.0)
        for qty in (small["slot"]["qty"], 10):
            self.assertGreaterEqual(small["slot"]["qty"], 1)

    def test_blocked_by_guard_conditions(self):
        low = allocate_slot("RELIANCE.NS", 100.0, 3900.0, 3900.0, [], default_plan())
        self.assertFalse(low["allowed"])
        self.assertIn("KILL_SWITCH_EQUITY", low["reasons"])
        dup = allocate_slot("RELIANCE.NS", 100.0, 5000.0, 5000.0, ["RELIANCE.NS"], default_plan())
        self.assertIn("DUPLICATE_POSITION", dup["reasons"])
        ten = ["S%d.NS" % i for i in range(10)]
        full = allocate_slot("NEW.NS", 100.0, 5000.0, 4000.0, ten, default_plan())
        self.assertFalse(full["allowed"])
        self.assertIn("MAX_SLOTS", full["reasons"])
        tiny = allocate_slot("COSTLY.NS", 499.0, 5000.0, 5000.0, [], default_plan())
        self.assertFalse(tiny["allowed"])
        self.assertIn("SLOT_CAP_TOO_SMALL", tiny["reasons"])
        self.assertFalse(tiny["forced"])

    def test_guard_limits_and_kill_switch(self):
        g = PortfolioGuard(5000.0, "2026-10-19")
        self.assertFalse(g.kill_switch_active())
        self.assertTrue(g.check_entry("AAA.NS")["allowed"])
        g.record_realized_net(-1000.0)
        self.assertEqual(g.equity(), 4000.0)
        self.assertFalse(g.kill_switch_active())  # below 4000, not at 4000
        self.assertTrue(g.daily_loss_breached())
        check = g.check_entry("AAA.NS")
        self.assertFalse(check["allowed"])
        self.assertIn("DAILY_LOSS_LIMIT", check["reasons"])
        g.record_realized_net(-0.01)
        self.assertTrue(g.kill_switch_active())
        check2 = g.check_entry("AAA.NS")
        self.assertFalse(check2["allowed"])
        self.assertIn("KILL_SWITCH_EQUITY", check2["reasons"])
        snap = g.snapshot()
        self.assertTrue(snap["kill_switch_active"])
        self.assertFalse(snap["new_entries_allowed"])
        self.assertTrue(any("KILL_SWITCH_EQUITY" in b["reasons"] for b in g.blocks))

    def test_guard_slots_and_marks(self):
        g = PortfolioGuard(5000.0, "2026-10-19")
        for i in range(10):
            g.open_slot("S%d.NS" % i, 4, 100.0)
        self.assertFalse(g.check_entry("NEW.NS")["allowed"])
        with self.assertRaises(IndiaV3Error):
            g.open_slot("NEW.NS", 1, 100.0)
        g2 = PortfolioGuard(5000.0, "2026-10-19")
        with self.assertRaises(IndiaV3Error):
            g2.open_slot("BIG.NS", 6, 100.0)
        g2.open_slot("AAA.NS", 4, 100.0)
        g2.mark("AAA.NS", 90.0)
        self.assertAlmostEqual(g2.unrealized(), -40.0)
        self.assertAlmostEqual(g2.equity(), 4960.0)
        closed = g2.close_slot("AAA.NS", 110.0)
        self.assertAlmostEqual(closed["gross_pnl"], 40.0)
        self.assertAlmostEqual(g2.equity(), 5040.0)

    def test_session_authorization_is_explicit_and_one_day(self):
        auth = authorize_session("2026-10-19", "yes", "Preetham", 5000, 1000, ["RELIANCE.NS"])
        self.assertTrue(auth.is_valid_for("2026-10-19"))
        self.assertFalse(auth.is_valid_for("2026-10-20"))
        rec = auth.record()
        self.assertTrue(rec["explicit_yes"])
        self.assertFalse(rec["live_execution_enabled"])
        self.assertTrue(rec["single_session_only"])
        for bad in ("y", "Yes please", "", "no", True):
            with self.assertRaises(IndiaV3Error):
                SessionAuthorization("2026-10-19", "Preetham", 5000, 1000, authorization_text=bad)
        with self.assertRaises(IndiaV3Error):
            SessionAuthorization("2026-10-19", "Preetham", 6000, 1000)
        with self.assertRaises(IndiaV3Error):
            SessionAuthorization("2026-10-19", "Preetham", 5000, 1500)
        with self.assertRaises(IndiaV3Error):
            SessionAuthorization("2026-10-19", "", 5000, 1000)


class ReconciliationTests(unittest.TestCase):
    def _planned(self):
        return [
            {"order_reference_id": "ref-buy", "symbol": "RELIANCE.NS", "side": "BUY", "qty": 4},
            {"order_reference_id": "ref-sell", "symbol": "RELIANCE.NS", "side": "SELL", "qty": 4},
            {"order_reference_id": "ref-open", "symbol": "TCS.NS", "side": "BUY", "qty": 1},
            {"order_reference_id": "ref-missing", "symbol": "INFY.NS", "side": "BUY", "qty": 2},
        ]

    def test_actual_trade_rows_only_and_unverified_is_zero(self):
        orders = [
            {"groww_order_id": "O1", "order_reference_id": "ref-buy", "trading_symbol": "RELIANCE",
             "transaction_type": "BUY", "order_status": "EXECUTED"},
            {"groww_order_id": "O2", "order_reference_id": "ref-sell", "trading_symbol": "RELIANCE",
             "transaction_type": "SELL", "order_status": "EXECUTED"},  # says filled, no trade rows
            {"groww_order_id": "O3", "order_reference_id": "ref-open", "trading_symbol": "TCS",
             "transaction_type": "BUY", "order_status": "OPEN"},
            {"groww_order_id": "O9", "order_reference_id": "ref-rogue", "trading_symbol": "WIPRO",
             "transaction_type": "BUY", "order_status": "EXECUTED"},
        ]
        trades = [
            {"groww_order_id": "O1", "quantity": 4, "price": 100.0},
            {"groww_order_id": "O1", "quantity": 0, "price": 100.0},  # ignored bad row
        ]
        rec = reconcile_executions(self._planned(), orders, trades)
        by_ref = {i["order_reference_id"]: i for i in rec["items"]}
        self.assertEqual(by_ref["ref-buy"]["status"], "RECONCILED")
        self.assertEqual(by_ref["ref-buy"]["filled_qty"], 4)
        self.assertEqual(by_ref["ref-buy"]["avg_fill_price"], 100.0)
        self.assertEqual(by_ref["ref-buy"]["value_inr"], 400.0)
        self.assertEqual(by_ref["ref-sell"]["status"], "UNVERIFIED")
        self.assertEqual(by_ref["ref-sell"]["filled_qty"], 0)
        self.assertFalse(by_ref["ref-sell"]["assumed_fill"])
        self.assertEqual(by_ref["ref-open"]["status"], "PENDING")
        self.assertEqual(by_ref["ref-open"]["filled_qty"], 0)
        self.assertEqual(by_ref["ref-missing"]["status"], "NOT_FOUND")
        self.assertEqual(len(rec["unplanned_orders"]), 1)
        self.assertEqual(rec["unplanned_orders"][0]["order_reference_id"], "ref-rogue")
        self.assertFalse(rec["all_reconciled"])
        self.assertFalse(rec["assumed_fills"])
        self.assertEqual(rec["totals"]["buy_value_inr"], 400.0)
        self.assertEqual(rec["totals"]["sell_value_inr"], 0.0)
        self.assertGreater(rec["totals"]["charges_inr"], 0)

    def test_partial_and_clean_reconciliation(self):
        orders = [
            {"growwOrderId": "O1", "orderReferenceId": "ref-buy", "orderStatus": "COMPLETE"},
            {"growwOrderId": "O2", "orderReferenceId": "ref-sell", "orderStatus": "COMPLETE"},
        ]
        trades = [
            {"groww_order_id": "O1", "quantity": 2, "price": 100.0},
            {"groww_order_id": "O1", "quantity": 2, "price": 102.0},
            {"groww_order_id": "O2", "quantity": 4, "price": 110.0},
        ]
        planned = self._planned()[:2]
        rec = reconcile_executions(planned, orders, trades)
        self.assertEqual(rec["items"][0]["avg_fill_price"], 101.0)
        self.assertEqual(rec["items"][0]["status"], "RECONCILED")
        self.assertEqual(rec["items"][1]["status"], "RECONCILED")
        self.assertTrue(rec["all_reconciled"])
        # partial fill case
        rec2 = reconcile_executions(planned, orders, [trades[0], trades[2]])
        self.assertEqual(rec2["items"][0]["status"], "PARTIAL")
        self.assertEqual(rec2["items"][0]["filled_qty"], 2)
        self.assertFalse(rec2["all_reconciled"])
        # unplanned trade row is reported, not ignored
        rec3 = reconcile_executions(planned, orders, trades + [{"groww_order_id": "O9", "quantity": 1, "price": 50}])
        self.assertEqual(len(rec3["unplanned_trades"]), 1)
        self.assertFalse(rec3["all_reconciled"])

    def test_daily_net_pnl_report_uses_reconciled_fills(self):
        orders = [
            {"groww_order_id": "O1", "order_reference_id": "ref-buy", "order_status": "COMPLETE"},
            {"groww_order_id": "O2", "order_reference_id": "ref-sell", "order_status": "COMPLETE"},
        ]
        trades = [
            {"groww_order_id": "O1", "quantity": 4, "price": 100.0},
            {"groww_order_id": "O2", "quantity": 4, "price": 110.0},
        ]
        rec = reconcile_executions(self._planned()[:2], orders, trades)
        rep = daily_net_pnl_report("2026-10-19", 5000.0, rec, plan=default_plan())
        expected_charges = (charges.side_charges("buy", 400.0)["total_inr"]
                            + charges.side_charges("sell", 440.0)["total_inr"])
        self.assertAlmostEqual(rep["gross_pnl_inr"], 40.0)
        self.assertAlmostEqual(rep["charges_inr"], round(expected_charges, 2))
        self.assertAlmostEqual(rep["net_pnl_inr"], round(40.0 - expected_charges, 2))
        self.assertAlmostEqual(rep["ending_equity_inr"], round(5000.0 + rep["net_pnl_inr"], 2))
        self.assertTrue(rep["reconciliation_clean"])
        self.assertFalse(rep["assumed_fills"])
        self.assertFalse(rep["kill_switch_active"])
        self.assertEqual(rep["reconciled_trades"], 2)
        self.assertIn("Not financial advice", rep["disclaimer"])
        # loss day near the floor triggers the kill switch
        rec_loss = reconcile_executions(
            self._planned()[:2],
            [{"groww_order_id": "O1", "order_reference_id": "ref-buy", "order_status": "COMPLETE"},
             {"groww_order_id": "O2", "order_reference_id": "ref-sell", "order_status": "COMPLETE"}],
            [{"groww_order_id": "O1", "quantity": 4, "price": 100.0},
             {"groww_order_id": "O2", "quantity": 4, "price": 60.0}],
        )
        rep2 = daily_net_pnl_report("2026-10-19", 4100.0, rec_loss, plan=default_plan())
        self.assertTrue(rep2["kill_switch_active"])
        self.assertFalse(rep2["new_entries_allowed_after_close"])
        # open day is flagged as not flat
        rec_open = reconcile_executions(self._planned()[:1], [
            {"groww_order_id": "O1", "order_reference_id": "ref-buy", "order_status": "COMPLETE"}],
            [{"groww_order_id": "O1", "quantity": 4, "price": 100.0}])
        rep3 = daily_net_pnl_report("2026-10-19", 5000.0, rec_open, 420.0, 20.0, default_plan())
        self.assertFalse(rep3["reconciliation_clean"])
        self.assertIn("positions still open; day is not flat", rep3["reconciliation_reasons"])
        self.assertAlmostEqual(rep3["ending_equity_inr"], round(5000.0 - rep3["charges_inr"] + 20.0, 2))

    def test_cli_validate_allocate_reconcile_report_authorize(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(india_v3.main(["validate-plan", "--plan", PLAN_PATH]), 0)
        self.assertIn("Plan valid", buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = india_v3.main(["allocate", "--plan", PLAN_PATH, "--symbol", "RELIANCE.NS",
                                  "--price", "100", "--equity", "5000", "--cash", "5000", "--json"])
        self.assertEqual(code, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["allowed"])
        self.assertEqual(out["slot"]["qty"], 4)
        d = tempfile.mkdtemp()
        planned = self._planned()[:2]
        orders = [{"groww_order_id": "O1", "order_reference_id": "ref-buy", "order_status": "COMPLETE"},
                  {"groww_order_id": "O2", "order_reference_id": "ref-sell", "order_status": "COMPLETE"}]
        trades = [{"groww_order_id": "O1", "quantity": 4, "price": 100.0},
                  {"groww_order_id": "O2", "quantity": 4, "price": 110.0}]
        for name, doc in (("planned.json", planned), ("orders.json", orders), ("trades.json", trades)):
            with open(os.path.join(d, name), "w") as fh:
                json.dump(doc, fh)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = india_v3.main(["report", "--plan", PLAN_PATH, "--day", "2026-10-19",
                                  "--starting-equity", "5000",
                                  "--plan-orders", os.path.join(d, "planned.json"),
                                  "--groww-orders", os.path.join(d, "orders.json"),
                                  "--groww-trades", os.path.join(d, "trades.json"),
                                  "--write", os.path.join(d, "report.json"), "--json"])
        self.assertEqual(code, 0)
        rep = json.loads(buf.getvalue())
        self.assertEqual(rep["date"], "2026-10-19")
        self.assertTrue(os.path.exists(os.path.join(d, "report.json")))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = india_v3.main(["authorize", "--date", "2026-10-19", "--typed", "yes", "--by", "Preetham"])
        self.assertEqual(code, 0)
        self.assertIn("one day only", buf.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = india_v3.main(["authorize", "--date", "2026-10-19", "--typed", "ok", "--by", "Preetham"])
        self.assertEqual(code, 2)
        self.assertIn("yes", err.getvalue())


class SimulatorV3Tests(unittest.TestCase):
    def setUp(self):
        self.day = datetime.date(2026, 10, 19)

    def _cfg(self, **kw):
        cfg = {
            "market": "india", "starting_cash": 5000.0, "fee_bps": 0.0, "slippage_bps": 0.0,
            "position_pct": 25.0, "stop_pct": 1.0, "target_r": 2.0, "breakout_lookback": 2,
            "max_holding_bars": 10, "max_concurrent_positions": 10, "max_trades_per_day": 10,
            "max_daily_loss_pct": 50.0, "max_daily_drawdown_pct": 50.0,
            "cooldown_bars_after_loss": 0, "eod_flat_time": "15:15", "lot_size": 1,
            "min_price": 1.0, "partial_fill_ratio": 1.0, "reject_symbols": [],
            "max_data_age_seconds": 0, "kill_switch": False,
            "max_per_slot": 500.0, "max_slots": 10, "charge_model": "india_intraday",
        }
        cfg.update(kw)
        return cfg

    def test_per_slot_cap_with_real_groww_charges(self):
        res = simulator.StrategyEngine(self._cfg()).run({"AAA.NS": target_day(self.day)})
        self.assertEqual(res["currency"], "INR")
        t = res["closed_trades"][0]
        self.assertEqual(t["qty"], 4)
        self.assertLessEqual(t["entry_price"] * t["qty"] + t["fees"], 500.0 + 0.05)
        self.assertGreater(t["fees"], 0.0)
        self.assertTrue(res["reconciliation"]["reconciled"])
        s = res["sessions"][0]
        self.assertEqual(s["max_per_slot"], 500.0)
        self.assertAlmostEqual(t["net_pnl"], round(t["gross_pnl"] - t["fees"], 2), places=2)

    def test_max_slots_caps_open_positions(self):
        # BBB.NS ends at 09:40 so it signals once while AAA.NS is pending and never re-signals
        res = simulator.StrategyEngine(self._cfg(max_slots=1)).run(
            {"AAA.NS": target_day(self.day), "BBB.NS": target_day(self.day)[:6]})
        self.assertEqual(res["summary"]["trades"], 1)
        self.assertTrue(any(d["symbol"] == "BBB.NS" and d["reason"] == "MAX_CONCURRENT_POSITIONS"
                            for d in res["decisions"]))
        self.assertFalse(any(t["symbol"] == "BBB.NS" for t in res["closed_trades"]))

    def test_absolute_daily_loss_limit_blocks_new_entries(self):
        a = stop_day(self.day)
        c = breakout_day(self.day)
        for i in range(len(c)):
            c[i]["time"] = ist_ts(self.day, "09:25", i * 5)
        cfg = self._cfg(max_daily_loss=5.0)
        res = simulator.StrategyEngine(cfg).run({"AAA.NS": a, "CCC.NS": c})
        reasons = [(d["symbol"], d["behavior"] if "behavior" in d else d["action"], d["reason"])
                   for d in res["decisions"]]
        self.assertIn(("AAA.NS", "exit_filled", "stop"), reasons)
        self.assertIn(("CCC.NS", "entry_blocked", "DAILY_LOSS_LIMIT"), reasons)
        self.assertFalse(any(tr["symbol"] == "CCC.NS" for tr in res["closed_trades"]))
        self.assertEqual(res["sessions"][0]["daily_loss_limit"], 5.0)

    def test_equity_kill_switch_blocks_new_entries(self):
        a = stop_day(self.day)
        c = breakout_day(self.day)
        for i in range(len(c)):
            c[i]["time"] = ist_ts(self.day, "09:25", i * 5)
        cfg = self._cfg(max_per_slot=None, position_pct=5.0, min_equity_kill_switch=4999.0)
        res = simulator.StrategyEngine(cfg).run({"AAA.NS": a, "CCC.NS": c})
        self.assertTrue(any(d["action"] == "kill_switch_equity" for d in res["decisions"]))
        self.assertFalse(any(tr["symbol"] == "CCC.NS" for tr in res["closed_trades"]))
        self.assertTrue(res["sessions"][0]["kill_switch_equity_hit"])
        # already below the floor at the open
        res2 = simulator.StrategyEngine(self._cfg(min_equity_kill_switch=5001.0)).run(
            {"AAA.NS": target_day(self.day)})
        self.assertEqual(res2["summary"]["trades"], 0)
        self.assertEqual(len(res2["fills"]), 0)
        self.assertTrue(any(d["action"] == "entry_blocked" and d["reason"] == "KILL_SWITCH_EQUITY"
                            for d in res2["decisions"]))

    def test_v3_plan_file_drives_simulator(self):
        plan, _ = load_plan(PLAN_PATH)
        cfg = dict(plan)
        cfg.update({"starting_cash": 5000.0, "symbols": [], "fee_bps": 0.0, "slippage_bps": 0.0,
                    "position_pct": 25.0, "target_r": 2.0, "breakout_lookback": 2,
                    "max_concurrent_positions": 10, "max_trades_per_day": 10,
                    "max_daily_loss_pct": 50.0, "max_daily_drawdown_pct": 50.0,
                    "cooldown_bars_after_loss": 0, "charge_model": "india_intraday",
                    "max_per_slot": plan["max_per_slot_inr"], "max_slots": plan["max_slots"],
                    "max_daily_loss": plan["daily_loss_limit_inr"],
                    "min_equity_kill_switch": plan["kill_switch_equity_inr"]})
        res = simulator.StrategyEngine(cfg).run({"AAA.NS": target_day(self.day)})
        self.assertEqual(res["closed_trades"][0]["qty"], 4)
        self.assertTrue(res["reconciliation"]["reconciled"])


if __name__ == "__main__":
    unittest.main()
