# Test Report

Environment: Windows, Git Bash, Python 3.11.9, pytest 9.1.1. All tests run
offline. No live order was placed and no network broker call was made.

## Final test run

Command: `python -m pytest tests -q` from the `day-trader-skill` folder.

Result: **394 passed in 46.85s**, exit code 0.

Additional checks:

- `python -m unittest discover -s tests`: Ran 394 tests in 53.032s, OK, exit
  code 0.
- `bash scripts/smoke_check.sh`: exit code 0. Pytest passed 394 tests, Groww
  status showed READ_ONLY with no token, and the paper simulator ran the
  offline fixture with a reconciled result. No live order was placed.
- `python -m trader_core.india_v3 validate-plan --plan
  trader-budget/config.india.v3.example.json`: plan valid, exit code 0.
- `python trader-groww/groww_cli.py preview ...`: valid preview, all gates
  false, nothing sent.

## Test coverage added in this version

| File | Covers |
| --- | --- |
| `tests/test_core_markets.py` | Market profiles, timezones, symbols, price format, holidays |
| `tests/test_core_workspace.py` | Envelope, atomic writes, staleness, path safety, redaction, config validation |
| `tests/test_india.py` | NSE symbol dots, quotes in rupees, daily scan, opening-range breakout |
| `tests/test_simulator.py` | Paper broker accounting, determinism, fees, slippage, limits, reports, walk-forward |
| `tests/test_india_v3.py` | Charges, plan limits, slot allocation with charges, portfolio guard, session authorization, reconciliation, daily net P&L report, simulator Version 3 options |
| `tests/test_groww.py` | Read-only client, GET allowlist, blocked order methods, error handling, preview gates, CLI |
| `tests/test_workflow_acceptance.py` | Pipeline gate, paper default, blocked live orders, workspace round trip, 13 skills |
| `tests/test_repo.py` | Skill folders, root layout, safety text, README copy, no em dashes, no personal email, Python 3.8 compatibility of original skills |

Original upstream tests for the eleven skills also run and pass.

## Fixes made during this round

- Simulator breakout check skips the previous-window comparison until enough
  bars exist instead of raising `ValueError`.
- Simulator cooldown applies only when `cooldown_bars_after_loss` is above
  zero, and a symbol does not re-enter on the same bar it exits.
- The daily loss limit now latches when a losing exit pushes realized net
  past the limit, even if a later exit on the same bar wins.
- India daily scan setup reason includes the setup name.
- `test_entry` pins the clock to the fixture date so the 60-day Yahoo range
  check stays stable as the real date moves.
- `test_repo` root check compares exact ignored folder names so `.gitignore`
  is not skipped by the `.git` prefix rule.
- `test_india` uses `tzinfo=IST` (ZoneInfo has no `localize`) and a real
  spark-shaped payload for the scanner parser.
- `test_simulator` paper broker test uses enough starting cash for the buy
  plus fee; the eod test extends sideways bars that do not hit the stop.
- Added "yes" safety wording to `trader-simulator/SKILL.md`.
- Added `/trader-simulator` and `/trader-groww` entries to the README.

## Not checked here

- Live Groww API calls (no token used, by design).
- Live order placement (disabled by design).
- Real Groww contract notes. Charge rates are estimates from Groww's
  published schedule checked on 2026-12-16.

## Web platform test run

- Backend web tests: 48 passed.
- Frontend tests: 7 passed.
- Frontend production build: passed.
- Broker integrations verified against official docs (Groww, Angel One).
- No live broker network calls were made.
