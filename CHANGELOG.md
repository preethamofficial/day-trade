# Changelog

## 3.0.0 (unreleased)

### Added

- Version 3 India plan config: `trader-budget/config.india.v3.example.json`.
  INR 5,000 max capital, 10 slots, INR 500 per slot including brokerage and
  taxes, 20 percent per-position stop-loss, INR 1,000 daily portfolio loss
  limit, kill switch below INR 4,000 equity. NSE cash equities through Groww.
- `trader_core.charges`: NSE cash-equity brokerage and tax estimate for
  intraday and delivery.
- `trader_core.india_v3`: plan validation, charge-aware slot allocation,
  portfolio guard, explicit one-session authorization, Groww execution
  reconciliation from actual trade rows, and the daily net P&L report.
- Simulator options: `max_per_slot`, `max_slots`, `max_daily_loss`,
  `min_equity_kill_switch`, `charge_model`.
- `docs/INDIA_TRADING_PLAN_V3.md`.
- Tests for charges, Version 3 plan, guards, reconciliation, Groww client,
  and workflow acceptance.
- Offline simulator fixture and `scripts/make_sim_fixture.py`.

### Changed

- `docs/INDIA_MARKET_GUIDE.md` and README list the Version 3 plan and the
  two new skills.
- Simulator cooldown applies only when `cooldown_bars_after_loss` is above
  zero. A symbol does not re-enter on the same bar it exits.

### Fixed

- Simulator breakout check no longer raises on short candle history when
  the prior comparison window is empty.
- India daily scan setup reasons include the setup name.

## 2.0.0

### Added

- Eleven original day-trading skills from the upstream repository, still
  Python 3.8 compatible.
- Shared `trader_core` package: markets, workspace, config, simulator,
  groww, india, workflow.
- `trader-simulator` local paper simulator skill.
- `trader-groww` read-only Groww connector and order preview skill.
- India Version 2 example config `trader-budget/config.india.example.json`.
- NSE dot symbol patches in scanner, entry, news, alerts and timemachine.
- `.env.example`, `.gitignore`, smoke check scripts, and tests.
- Documentation set under `docs/`.

## Web platform

Added FastAPI/SQLite backend, React frontend, broker adapters, AI discovery, paper execution, modes, reports, tests and docs.
