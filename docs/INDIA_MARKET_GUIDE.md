# India Market Guide

## Session and symbols

- Timezone: `Asia/Kolkata` (IST), no daylight saving.
- NSE regular session: 09:15 to 15:30 IST, Monday to Friday. The project does
  not ship an exchange holiday calendar; pass `market_holidays` or use the
  profile's weekday check.
- Symbols keep the dot: `RELIANCE.NS`, `TCS.NS`. Indices start with `^`:
  `^NSEI`, `^NSEBANK`.
- Prices and money print in rupees (INR) with Indian digit grouping.
- No SEC or Pelosi tools run on this market. India tools are in
  `trader_core.india`.

## Commands

```bash
python -m trader_core.india quote RELIANCE.NS ^NSEI
python -m trader_core.india daily --symbols RELIANCE.NS,^NSEI --min-price 0 --min-volume 0
python -m trader_core.india orb --symbols RELIANCE.NS --at 09:45
python -m trader_core.india orb --symbols RELIANCE.NS --date 2026-10-19 --at 15:30 --offline bundle.json
```

- `quote` prints the price, data time, freshness status and an unofficial
  data warning. Missing data returns `DATA_UNAVAILABLE` with no price.
- `daily` computes daily setups with the upstream scanner rules, using IST
  dates. Today's daily candle counts only after 15:30 IST.
- `orb` checks the NSE opening range from 09:15 IST. It reports `WAITING`,
  `TRIGGERED`, `EXPIRED`, `NO_DATA` or `CLOSED`.

All three accept `--offline FILE` for saved Yahoo payloads and `--json`.
Indices are quote-only by default; the daily scan may skip index symbols
without a setup.

## Local paper simulator

```bash
python trader-simulator/sim.py run \
  --candles tests/fixtures/trader-simulator/india-sample.json \
  --market india --starting-cash 5000
```

To use the Groww NSE intraday charge estimate, add
`"charge_model": "india_intraday"` to the simulator config.

## Groww read-only connector

```bash
python trader-groww/groww_cli.py status
python trader-groww/groww_cli.py profile
python trader-groww/groww_cli.py holdings
python trader-groww/groww_cli.py orders --segment CASH
python trader-groww/groww_cli.py preview --symbol RELIANCE --price 100 --quantity 4 --stop 80
```

Set `GROWW_ACCESS_TOKEN` locally before connecting. The token expires daily
at 06:00 IST. The client is GET-only on an allowlist and cannot place,
modify or cancel orders. The preview never sends anything; all gates stay
false.

## Version 2 and Version 3 configs

- `trader-budget/config.india.example.json`: Version 2, unchanged.
- `trader-budget/config.india.v3.example.json`: Version 3 plan with the
  INR 5,000 capital cap, 10 slots, INR 500 per slot including charges, a 20
  percent stop, a INR 1,000 daily loss limit and a INR 4,000 equity kill
  switch. See `docs/INDIA_TRADING_PLAN_V3.md`.

## Compliance and safety

- SEBI's algorithm trading rules for retail investors require broker
  registration and approvals before automated order flow. Read
  `docs/INDIA_ALGO_COMPLIANCE_CHECK.md` before any live use.
- The project keeps live order placement disabled.
- Yahoo NSE data is free and unofficial. Verify prices with your broker.
- Not financial advice. Most day traders lose money.
