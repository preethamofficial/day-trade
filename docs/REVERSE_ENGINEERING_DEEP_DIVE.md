# Reverse Engineering Deep Dive

This note records how the upstream repository was read and rebuilt into this
extended project.

## Upstream structure

The upstream repository is a set of Claude skills. Each folder holds a
`SKILL.md` and usually one standard-library Python script. The scripts share
a `trader/` working folder and pass JSON files between steps. There is a
plugin manifest in `.claude-plugin/` and a unittest suite in `tests/`.

## Observed conventions

- CLI style: `argparse` subcommands, `--write` to save output, plain text for
  humans and JSON for machines.
- Artifacts: JSON with plain keys; CSV for ledgers.
- Data: Yahoo Finance chart endpoints, Nasdaq Trader symbol files, SEC EDGAR
  JSON, House Clerk HTML/XML.
- Safety: the `SKILL.md` files repeat "not financial advice" and require a
  typed `yes` before an order. The Python tools do not place orders.
- Symbol munging: US tickers convert `.` to `-` for Yahoo. This is wrong for
  NSE symbols and indices, so patches check for `.NS` and `^`.

## What was rebuilt

- `trader_core.markets`: profiles for US, India, crypto and forex with
  session times, timezones, currency, lot handling, symbol normalization
  and price formatting.
- `trader_core.workspace`: a single envelope for new artifacts with schema
  version, run id, symbol, market, provenance, warnings and payload, plus
  atomic JSON writes, staleness checks and secret redaction.
- `trader_core.config`: defaults, migration and strict validation, with
  ambiguous paper values resolving to paper.
- `trader_core.simulator`: a virtual broker with cash, positions, orders,
  fills, fees, slippage, partial fills and rejections; a deterministic
  breakout engine; daily reports; and a chronological walk-forward split.
- `trader_core.groww`: a GET-only client for the documented Groww read-only
  endpoints, plus a Stage 2 order preview that never sends.
- `trader_core.india`: NSE quote, daily scan and opening-range breakout
  using IST dates and rupees, reusing the upstream scanner setup rules for
  daily scans.
- `trader_core.charges`: NSE cash-equity brokerage and tax estimates for
  intraday and delivery.
- `trader_core.india_v3`: Version 3 bounds, slot sizing with charges,
  portfolio guard, one-session authorization, execution reconciliation from
  actual broker trade rows, and the daily net P&L report.
- `trader_core.workflow`: stage tracking for scanner through broker and a
  read-only order preparation gate.

## Testing approach

- Fixtures cut from real data reproduce the upstream numbers.
- New synthetic candle helpers (`tests/_sim_helpers.py`) test the simulator
  deterministically.
- Groww tests inject a fake transport; no network call is made.
- India tests inject fake fetch functions and saved Yahoo payloads.
- No test places a live order or needs a real token.
