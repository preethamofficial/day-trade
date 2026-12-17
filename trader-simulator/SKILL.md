---
name: trader-simulator
description: >-
  Local Paper Simulator and Strategy Tester. Runs a deterministic breakout
  strategy on historical or fixture candles with a virtual cash balance, fees,
  slippage, partial fills, rejected orders and simulated stop and target exits.
  Enforces daily loss, drawdown, trade-count, position-count and cooldown limits.
  Writes machine-readable JSON and CSV plus a readable daily report. It never
  calls a broker or any network endpoint, and it is the default execution
  environment for automated strategy tests. Use when the user says "paper
  trade this strategy", "simulate a day", "show today's paper report",
  "test the rules on past candles", or "walk-forward test".
argument-hint: "[run | walk-forward | report]"
---

# trader-simulator

The Local Paper Simulator is the default execution environment. It uses
virtual money and a local order book. It has no broker code and no network
code. Nothing in this skill can place a real order.

`${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/sim.py" run --candles candles.json --config sim.json --report-dir trader/reports
python3 "${CLAUDE_SKILL_DIR}/sim.py" run --candles candles.json --starting-cash 10000 --market india
python3 "${CLAUDE_SKILL_DIR}/sim.py" walk-forward --candles candles.json --train 10 --validation 5 --test 5
python3 "${CLAUDE_SKILL_DIR}/sim.py" show --report trader/reports/daily-report-2026-10-19.json
```

## What it reads and writes

| file | what |
| --- | --- |
| candles file | `{symbol: [{time, open, high, low, close, volume}, ...]}` |
| sim config | rules: stops, targets, limits, fees, slippage (see defaults below) |
| `trader/reports/daily-report-<date>.json` | full report with provenance envelope |
| `trader/reports/daily-report-<date>.csv` | closed trade ledger |
| `trader/reports/daily-report-<date>.md` | plain-language report |

## Rules the engine enforces

- Decisions use closed candles only. A breakout at bar i fills at bar i+1 open.
- One bar that touches both stop and target is scored stop-first (conservative).
- A gap through the stop fills at the bar open, not at the stop price.
- Fees (basis points) and slippage (basis points) apply on both sides.
- Partial fills and rejected orders are simulated and recorded.
- Daily loss limit and drawdown limit stop NEW entries. Open positions are
  still managed and exited by their rules.
- Duplicate entries for the same symbol are blocked.
- Position size uses risk per trade or position percent, capped by virtual cash.
- A kill switch blocks new entries. Policy `manage_existing` keeps exits active;
  `close_all` closes positions at the next bar close.
- Every decision, including no-trade decisions and blocked entries, is logged
  with timestamp, symbol, reason, price and rule version.

## Reports

Each daily report shows: mode (PAPER), market, currency, starting and ending
virtual equity, gross and net P&L, fees, unrealized P&L, trade count, win rate,
average win and loss, profit factor, expectancy, max drawdown, daily loss limit
usage, blocked and skipped counts, stale data incidents, best and worst trade,
and a reconciliation check between fills and cash.

A report also states whether the sample is large enough for any conclusion.
With a small number of trades it is not. A simulation is not a prediction.

## Walk-forward testing

`walk-forward` splits sessions chronologically into train, validation and test.
Rules are not tuned on the test slice. The out-of-sample result is reported
separately. Keep failed runs and experiment metadata.

## Safety

- Paper only. This skill never places, approves or schedules a real order. No order preview leaves this skill; a real order needs a separate explicit yes from the user.
- Not financial advice. Most day traders lose money. A simulation cannot see
  the future, a halt, a headline or an earnings report.
- Never treat a simulated result as a promise of profit.
- Live trading is disabled by default and requires a separate explicit review.
