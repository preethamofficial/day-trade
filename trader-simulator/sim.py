#!/usr/bin/env python3
"""CLI for the local paper simulator. Python 3.8 compatible wrapper."""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from trader_core import simulator  # noqa: E402


def _load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def cmd_run(a):
    candles = _load_json(a.candles)
    if isinstance(candles, dict) and "candles" in candles:
        candles = candles["candles"]
    cfg = {}
    if a.config:
        cfg = _load_json(a.config)
        if isinstance(cfg, dict) and "payload" in cfg and "schema_version" in cfg:
            cfg = cfg["payload"]
    if a.starting_cash is not None:
        cfg["starting_cash"] = a.starting_cash
    if a.market:
        cfg["market"] = a.market
    if a.starting_cash is None and "starting_cash" not in cfg:
        cfg["starting_cash"] = 10000.0
    result = simulator.StrategyEngine(cfg).run(candles)
    summary = result["summary"]
    print("Mode: %s" % result["mode"])
    print("Market: %s, currency %s" % (result["market"], result["currency"]))
    print("Sessions: %d, trades: %d, net P&L: %s, ending cash: %s" % (
        len(result["sessions"]), summary["trades"], summary["net_pnl"], summary["ending_cash"]))
    print("Reconciled: %s (difference %s)" % (
        result["reconciliation"]["reconciled"], result["reconciliation"]["difference"]))
    if a.report_dir:
        for s in result["sessions"]:
            rep = simulator.build_daily_report(result, s["date"])
            paths = simulator.write_daily_report(rep, a.report_dir)
            print("Wrote %s, %s, %s" % (paths["json"], paths["csv"], paths["md"]))
    if a.json:
        print(json.dumps(result, indent=2))
    print(result["disclaimer"])
    return 0 if summary["trades"] >= 0 else 1


def cmd_walk_forward(a):
    candles = _load_json(a.candles)
    if isinstance(candles, dict) and "candles" in candles:
        candles = candles["candles"]
    cfg = _load_json(a.config) if a.config else {}
    res = simulator.walk_forward(candles, cfg, a.train, a.validation, a.test)
    print(json.dumps(res, indent=2))
    return 0


def cmd_show(a):
    doc = _load_json(a.report)
    if isinstance(doc, dict) and "payload" in doc:
        doc = doc["payload"]
    for k in ("date", "mode", "market", "currency", "starting_equity", "ending_equity",
              "realized_pnl_net", "trades", "win_rate", "profit_factor", "expectancy",
              "max_drawdown", "blocked", "skipped", "rejected_orders"):
        print("%-20s %s" % (k, doc.get(k)))
    print(doc.get("disclaimer", "Simulation only, not financial advice."))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="trader-simulator", description="Local paper simulator (no broker, no network)")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the strategy on candles")
    r.add_argument("--candles", required=True)
    r.add_argument("--config")
    r.add_argument("--starting-cash", type=float)
    r.add_argument("--market", choices=["us", "india", "crypto", "forex"])
    r.add_argument("--report-dir")
    r.add_argument("--json", action="store_true")
    w = sub.add_parser("walk-forward", help="chronological train/validation/test split")
    w.add_argument("--candles", required=True)
    w.add_argument("--config")
    w.add_argument("--train", type=int, required=True)
    w.add_argument("--validation", type=int, default=0)
    w.add_argument("--test", type=int, required=True)
    s = sub.add_parser("show", help="show a saved daily report")
    s.add_argument("--report", required=True)
    a = p.parse_args(argv)
    try:
        if a.cmd == "run":
            return cmd_run(a)
        if a.cmd == "walk-forward":
            return cmd_walk_forward(a)
        return cmd_show(a)
    except (simulator.SimError, OSError, ValueError, KeyError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
