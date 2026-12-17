import copy
import datetime
import json
import os
import tempfile
import unittest

from _load import ROOT
from _sim_helpers import breakout_day, both_day, day_bars, ist_ts, stop_day, target_day
from trader_core import simulator
from trader_core.simulator import DataQualityError, PaperBroker, SimError, StrategyEngine
from trader_core.workspace import read_artifact


def base_cfg(**kw):
    cfg = {
        "market": "india", "starting_cash": 10000.0, "fee_bps": 0.0, "slippage_bps": 0.0,
        "position_pct": 25.0, "stop_pct": 1.0, "target_r": 2.0, "breakout_lookback": 2,
        "max_holding_bars": 10, "max_concurrent_positions": 2, "max_trades_per_day": 5,
        "max_daily_loss_pct": 50.0, "max_daily_drawdown_pct": 50.0,
        "cooldown_bars_after_loss": 0, "eod_flat_time": "15:15", "lot_size": 1,
        "min_price": 1.0, "partial_fill_ratio": 1.0, "reject_symbols": [],
        "max_data_age_seconds": 0, "kill_switch": False,
    }
    cfg.update(kw)
    return cfg


class PaperBrokerTests(unittest.TestCase):
    def test_paper_only_and_no_network_attributes(self):
        b = PaperBroker(1000.0, fee_bps=10, slippage_bps=10)
        self.assertTrue(b.assert_paper_only())
        self.assertEqual(b.MODE, "PAPER")
        for name in ("place_order", "urlopen", "requests", "session", "groww"):
            self.assertFalse(hasattr(b, name))

    def test_buy_fee_slippage_sell_and_accounting(self):
        b = PaperBroker(2000.0, fee_bps=10, slippage_bps=10)
        o = b.submit("X", "buy", 10, 100.0, "t1")
        self.assertEqual(o["status"], "FILLED")
        self.assertAlmostEqual(o["avg_fill_price"], 100.1)
        self.assertAlmostEqual(o["fees"], round(100.1 * 10 * 0.001, 4))
        self.assertAlmostEqual(b.cash, 2000 - 1001.0 - o["fees"], places=2)
        s = b.submit("X", "sell", 10, 110.0, "t2", exit_reason="target")
        self.assertEqual(s["status"], "FILLED")
        self.assertAlmostEqual(s["avg_fill_price"], 109.89)
        trade = b.closed_trades[0]
        self.assertGreater(trade["net_pnl"], 0)
        self.assertAlmostEqual(trade["net_pnl"], trade["gross_pnl"] - trade["fees"], places=4)
        self.assertAlmostEqual(b.cash - b.starting_cash, trade["net_pnl"], places=2)

    def test_rejections_partial_fill_and_no_oversell(self):
        b = PaperBroker(100.0)
        o = b.submit("X", "buy", 10, 100.0, "t")
        self.assertEqual(o["status"], "REJECTED")
        self.assertIn("insufficient", o["reject_reason"])
        o = b.submit("X", "sell", 1, 100.0, "t")
        self.assertEqual(o["status"], "REJECTED")
        self.assertIn("more than held", o["reject_reason"])
        o = b.submit("X", "buy", 3, 10.0, "t")  # cash 100 cannot afford 30? it can
        self.assertEqual(o["status"], "FILLED")
        b2 = PaperBroker(1000.0)
        o = b2.submit("X", "buy", 10, 10.0, "t", partial_ratio=0.5)
        self.assertEqual(o["status"], "PARTIAL")
        self.assertEqual(o["filled_qty"], 5)
        self.assertEqual(b2.positions["X"]["qty"], 5)
        o = b2.submit("X", "buy", 10, 10.0, "t", reject=True)
        self.assertEqual(o["status"], "REJECTED")
        self.assertIn("simulated broker rejection", o["reject_reason"])
        o = b2.submit("X", "buy", 3, 10.0, "t", partial_ratio=0.1)
        self.assertEqual(o["status"], "PARTIAL")
        self.assertEqual(o["filled_qty"], 1)


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.day = datetime.date(2026, 10, 19)

    def test_target_win_arithmetic_and_no_lookahead(self):
        res = StrategyEngine(base_cfg()).run({"AAA.NS": target_day(self.day)})
        self.assertEqual(res["mode"], "PAPER (local simulator)")
        self.assertEqual(len(res["closed_trades"]), 1)
        t = res["closed_trades"][0]
        # Signal on 09:30 close (103.0); entry fills at next bar open (09:35), not the signal close
        self.assertEqual(t["entry_time"], ist_ts(self.day, "09:35"))
        self.assertAlmostEqual(t["entry_price"], 103.0)
        self.assertEqual(t["exit_reason"], "target")
        self.assertAlmostEqual(t["exit_price"], 105.06)  # 103 + 2 * (103 - 101.97)
        # qty = floor(25% of 10000 / 103) = 24
        self.assertEqual(t["qty"], 24)
        self.assertAlmostEqual(t["net_pnl"], round((105.06 - 103.0) * 24, 4))
        self.assertTrue(res["reconciliation"]["reconciled"])
        self.assertEqual(res["reconciliation"]["difference"], 0)
        # Signal decision exists and happens before entry
        actions = [(d["action"], d["symbol"]) for d in res["decisions"]]
        self.assertIn(("entry_signal", "AAA.NS"), actions)
        self.assertLess(actions.index(("entry_signal", "AAA.NS")), actions.index(("entry_filled", "AAA.NS")))

    def test_stop_loss_and_same_bar_conservative_stop_first(self):
        loss = StrategyEngine(base_cfg()).run({"AAA.NS": stop_day(self.day)})
        t = loss["closed_trades"][0]
        self.assertEqual(t["exit_reason"], "stop")
        self.assertAlmostEqual(t["exit_price"], 101.97)
        self.assertLess(t["net_pnl"], 0)
        both = StrategyEngine(base_cfg()).run({"AAA.NS": both_day(self.day)})
        tb = both["closed_trades"][0]
        self.assertEqual(tb["exit_reason"], "stop")
        self.assertLess(tb["net_pnl"], 0)
        self.assertEqual(len(both["closed_trades"]), 1)

    def test_fees_slippage_reconcile(self):
        res = StrategyEngine(base_cfg(fee_bps=10, slippage_bps=10)).run({"AAA.NS": target_day(self.day)})
        t = res["closed_trades"][0]
        self.assertAlmostEqual(t["entry_price"], round(103.0 * 1.001, 6))
        self.assertGreater(t["fees"], 0)
        self.assertTrue(res["reconciliation"]["reconciled"])
        self.assertAlmostEqual(res["reconciliation"]["closed_trades_net_sum"],
                               res["reconciliation"]["cash_change"], places=2)

    def test_daily_loss_limit_blocks_new_entries_but_manages_existing(self):
        # AAA stops out, BBB targets on the same 09:40 bar, CCC signals at 09:40 for a 09:45 entry
        a = stop_day(self.day)
        b = target_day(self.day)
        c = breakout_day(self.day)
        for i in range(6):
            c[i]["time"] = ist_ts(self.day, "09:25", i * 5)  # shift CCC by 2 bars
        for i in range(6, len(c)):
            c[i]["time"] = ist_ts(self.day, "09:25", i * 5)
        cfg = base_cfg(max_daily_loss_pct=0.05, max_concurrent_positions=3)
        res = StrategyEngine(cfg).run({"AAA.NS": a, "BBB.NS": b, "CCC.NS": c})
        reasons = [(d["symbol"], d["action"], d["reason"]) for d in res["decisions"]]
        self.assertIn(("AAA.NS", "exit_filled", "stop"), reasons)
        self.assertIn(("BBB.NS", "exit_filled", "target"), reasons)
        self.assertIn(("CCC.NS", "entry_blocked", "DAILY_LOSS_LIMIT"), reasons)
        # CCC never opened
        self.assertFalse(any(tr["symbol"] == "CCC.NS" for tr in res["closed_trades"]))
        # BBB was opened before the lock and still exited by its rule
        self.assertTrue(any(tr["symbol"] == "BBB.NS" and tr["exit_reason"] == "target"
                            for tr in res["closed_trades"]))

    def test_max_trades_per_day_and_duplicate_signals(self):
        a = target_day(self.day)
        # Add extra breakout bars after the first exit to try a second entry on the same symbol
        extra = [
            {"time": ist_ts(self.day, "09:45"), "open": 105.2, "high": 107.0, "low": 105.0, "close": 106.5},
            {"time": ist_ts(self.day, "09:50"), "open": 106.5, "high": 108.0, "low": 106.0, "close": 107.5},
            {"time": ist_ts(self.day, "09:55"), "open": 107.5, "high": 107.8, "low": 106.0, "close": 106.2},
        ]
        res = StrategyEngine(base_cfg(max_trades_per_day=1)).run({"AAA.NS": a + extra})
        self.assertEqual(res["summary"]["trades"], 1)
        self.assertTrue(any(d["reason"] == "MAX_TRADES_PER_DAY" for d in res["decisions"]))

    def test_concurrent_positions_limit(self):
        res = StrategyEngine(base_cfg(max_concurrent_positions=1)).run(
            {"AAA.NS": target_day(self.day), "BBB.NS": target_day(self.day)})
        self.assertTrue(any(d["reason"] == "MAX_CONCURRENT_POSITIONS" for d in res["decisions"]))
        self.assertLessEqual(len(res["closed_trades"]), 2)

    def test_cooldown_after_loss(self):
        a = stop_day(self.day)
        b = breakout_day(self.day)
        for i in range(len(b)):
            b[i]["time"] = ist_ts(self.day, "09:15", i * 5)
        res = StrategyEngine(base_cfg(cooldown_bars_after_loss=3, max_trades_per_day=5)).run(
            {"AAA.NS": a, "BBB.NS": b})
        self.assertTrue(any(d["reason"] == "COOLDOWN_AFTER_LOSS" for d in res["decisions"]))

    def test_kill_switch_blocks_new_entries(self):
        res = StrategyEngine(base_cfg(kill_switch=True)).run({"AAA.NS": target_day(self.day)})
        self.assertEqual(res["summary"]["trades"], 0)
        self.assertEqual(len(res["fills"]), 0)
        self.assertTrue(any(d["action"] == "kill_switch" for d in res["decisions"]))
        self.assertTrue(any(d["action"] == "entry_blocked" for d in res["decisions"]))

    def test_partial_fill_and_rejected_order(self):
        res = StrategyEngine(base_cfg(partial_fill_ratio=0.5)).run({"AAA.NS": target_day(self.day)})
        self.assertEqual(res["orders"][0]["status"], "PARTIAL")
        self.assertEqual(res["closed_trades"][0]["qty"], 12)
        self.assertTrue(res["reconciliation"]["reconciled"])
        rej = StrategyEngine(base_cfg(reject_symbols=["AAA.NS"])).run({"AAA.NS": target_day(self.day)})
        self.assertEqual(rej["summary"]["trades"], 0)
        self.assertTrue(any(o["status"] == "REJECTED" for o in rej["orders"]))
        self.assertTrue(any(d["action"] == "entry_rejected" for d in rej["decisions"]))

    def test_stale_data_blocks_entry(self):
        bars = target_day(self.day)
        for b in bars:
            b["received_at"] = "2026-10-19T00:00:00Z"
        res = StrategyEngine(base_cfg(max_data_age_seconds=60)).run({"AAA.NS": bars})
        self.assertEqual(res["summary"]["trades"], 0)
        self.assertTrue(any(d["reason"] == "DATA_STALE" for d in res["decisions"]))
        self.assertGreaterEqual(res["sessions"][0]["stale_data_incidents"], 1)

    def test_data_quality_duplicates_and_malformed(self):
        bars = copy.deepcopy(target_day(self.day))
        bars.append(dict(bars[0]))  # duplicate timestamp
        bars.append({"time": ist_ts(self.day, "11:00"), "open": 100, "high": 90, "low": 110, "close": 100})
        res = StrategyEngine(base_cfg()).run({"AAA.NS": bars})
        warnings = " ".join(res["data_warnings"]["AAA.NS"])
        self.assertIn("duplicate", warnings)
        self.assertIn("malformed", warnings)
        self.assertTrue(res["data_errors"]["AAA.NS"])
        self.assertEqual(len(res["closed_trades"]), 1)

    def test_missing_data_symbol_is_not_fabricated(self):
        res = StrategyEngine(base_cfg()).run({"AAA.NS": target_day(self.day)})
        self.assertIn("AAA.NS", res["summary"].get("open_positions", {}) or {"AAA.NS": None})
        res2 = StrategyEngine(base_cfg(symbols=["AAA.NS", "GONE.NS"])).run({"AAA.NS": target_day(self.day)})
        self.assertIn("no candle data", " ".join(res2["data_warnings"]["GONE.NS"]))

    def test_eod_flat_and_max_holding(self):
        day = self.day
        bars = breakout_day(day)[:5]  # signal at 09:30, entry at 09:35 open
        # Extend sideways from 09:40 until after 15:15 with no stop or target hit
        from _sim_helpers import IST
        t = datetime.datetime(2026, 10, 19, 9, 40, tzinfo=IST)
        while t <= datetime.datetime(2026, 10, 19, 15, 25, tzinfo=IST):
            bars.append({"time": t.isoformat(), "open": 103.0, "high": 103.4, "low": 102.8, "close": 103.1})
            t += datetime.timedelta(minutes=5)
        res = StrategyEngine(base_cfg(max_holding_bars=100)).run({"AAA.NS": bars})
        self.assertEqual(res["closed_trades"][0]["exit_reason"], "eod_flat")
        res2 = StrategyEngine(base_cfg(max_holding_bars=2)).run({"AAA.NS": bars})
        self.assertEqual(res2["closed_trades"][0]["exit_reason"], "max_holding")

    def test_reproducibility(self):
        candles = {"AAA.NS": target_day(self.day), "BBB.NS": stop_day(self.day)}
        r1 = StrategyEngine(base_cfg(fee_bps=5, slippage_bps=5)).run(candles)
        r2 = StrategyEngine(base_cfg(fee_bps=5, slippage_bps=5)).run(candles)
        self.assertEqual(json.dumps(r1, sort_keys=True), json.dumps(r2, sort_keys=True))

    def test_lot_size_and_market_currency(self):
        res = StrategyEngine(base_cfg(lot_size=10, market="india")).run({"AAA.NS": target_day(self.day)})
        self.assertEqual(res["currency"], "INR")
        self.assertEqual(res["closed_trades"][0]["qty"] % 10, 0)
        self.assertEqual(res["closed_trades"][0]["qty"], 20)

    def test_sessions_multiple_days_and_walk_forward(self):
        candles = {}
        dates = [datetime.date(2026, 10, 19 + i) for i in range(4)]
        for sym, day in zip(("AAA.NS", "BBB.NS", "CCC.NS", "DDD.NS"), dates):
            candles[sym] = target_day(day)
        res = StrategyEngine(base_cfg()).run(candles)
        self.assertEqual(len(res["sessions"]), 4)
        wf = simulator.walk_forward(candles, base_cfg(), 2, 1, 1)
        self.assertEqual(len(wf["split"]["train"]), 2)
        self.assertEqual(len(wf["split"]["test"]), 1)
        self.assertFalse(wf["segments"]["test"]["in_sample"])
        self.assertTrue(wf["segments"]["train"]["in_sample"])
        self.assertIsNotNone(wf["out_of_sample"])
        with self.assertRaises(SimError):
            simulator.walk_forward(candles, base_cfg(), 5, 1, 5)

    def test_daily_report_files_and_reconciliation(self):
        res = StrategyEngine(base_cfg(fee_bps=5, slippage_bps=5)).run(
            {"AAA.NS": target_day(self.day), "BBB.NS": stop_day(self.day)})
        rep = simulator.build_daily_report(res)
        self.assertEqual(rep["mode"], "PAPER (local simulator)")
        self.assertTrue(rep["reconciliation"]["reconciled"])
        ledger_net = round(sum(t["net_pnl"] for t in rep["trades_detail"]), 4)
        self.assertAlmostEqual(rep["realized_pnl_net"], ledger_net, places=2)
        self.assertAlmostEqual(rep["win_rate"], 0.5)
        out = tempfile.mkdtemp()
        paths = simulator.write_daily_report(rep, out)
        self.assertTrue(all(os.path.exists(p) for p in paths.values()))
        env = read_artifact(paths["json"], expected_type="daily_report")
        self.assertEqual(env["payload"]["mode"], "PAPER (local simulator)")
        with open(paths["csv"]) as fh:
            header = fh.readline()
        self.assertIn("net_pnl", header)
        self.assertIn("simulation", rep["disclaimer"].lower())


if __name__ == "__main__":
    unittest.main()
