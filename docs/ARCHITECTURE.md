# Architecture

This repository keeps the original eleven day-trading skills and adds a shared
package plus two new skills.

## Layout

- Eleven original skills: `trader-scanner`, `trader-news`, `trader-entry`,
  `trader-exit`, `trader-timemachine`, `trader-risk`, `trader-budget`,
  `trader-broker`, `trader-alerts`, `trader-analyst`, `trader-pelosi`.
  They stay standalone, standard-library Python and run on Python 3.8.
- `trader-simulator`: local paper simulator. Its CLI `sim.py` calls
  `trader_core.simulator`. It has no broker code and no network code.
- `trader-groww`: Groww read-only connector and order preview. Its CLI
  `groww_cli.py` calls `trader_core.groww`. Live order methods are disabled.
- `trader_core`: shared package that needs Python 3.9 or newer.
  - `markets.py`: market profiles (US, India, crypto, forex), sessions,
    timezones, symbols, price formatting.
  - `workspace.py`: versioned artifact envelope, atomic writes, staleness
    checks, secret redaction.
  - `config.py`: validated config with a safe paper default.
  - `simulator.py`: virtual broker, deterministic breakout engine, reports,
    walk-forward split.
  - `groww.py`: GET-only Groww client, read-only allowlist, order preview.
  - `india.py`: India NSE CLI (quote, daily scan, opening-range breakout).
  - `charges.py`: NSE cash-equity brokerage and tax estimate (intraday and
    delivery).
  - `india_v3.py`: Version 3 plan validation, slot allocation including
    charges, portfolio guard, session authorization, execution reconciliation,
    daily net P&L report.
  - `workflow.py`: pipeline stage tracking and order preparation gate.
- `tests/`: offline unittest and pytest suites, with fixtures under
  `tests/fixtures/`.
- `docs/`: guides, audits and safety notes.
- `scripts/`: smoke check scripts and the simulator fixture builder.

## Data flow

1. A skill writes a JSON artifact into `trader/` using the shared envelope:
   schema version, artifact type, run id, symbol, market, generated time,
   timezone, source, provenance, warnings, payload.
2. The next skill reads the artifact with `workspace.read_artifact`, which
   rejects missing, malformed, incompatible or stale files with a machine
   code (`DATA_UNAVAILABLE`, `DATA_STALE`, `ARTIFACT_INVALID`,
   `ARTIFACT_INCOMPATIBLE`).
3. `workflow.Pipeline` records each stage (`scanner`, `news`, `entry`,
   `exit`, `timemachine`, `budget`, `risk`, `broker`). A missing or failed
   stage blocks order preparation. Even a fully passed pipeline returns
   `live_order_allowed: False`.

## Safety boundary

- The simulator is paper only. The virtual broker has no order placement
  method and no network attributes.
- The Groww client accepts GET requests on an allowlist only. `place_order`,
  `modify_order` and `cancel_order` always raise `GrowwBlockedError`.
- The order preview has three closed gates: risk PASS, explicit user `yes`
  for that exact order, and broker-side approval. It returns `sent: False`.
- Live trading is disabled pending the compliance review.

## Market profiles

- US: `America/New_York`, 09:30 to 16:00, USD.
- India: `Asia/Kolkata`, 09:15 to 15:30 IST, no daylight saving, INR, NSE
  symbols keep the dot (`RELIANCE.NS`, `^NSEI`).
- Crypto and forex profiles exist in `trader_core.markets` for shared time
  and symbol handling.

## Web platform

FastAPI backend under backend/, React frontend under frontend/.
Broker adapters: Groww and Angel One.
SQLite stores users, broker connections, config, portfolio, orders, reports.
Frontend is served from frontend/dist by the backend.
