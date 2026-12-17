# Configuration

## Files

- `trader-budget/config.example.json`: US example config. Paper is the
  default.
- `trader-budget/config.india.example.json`: India Version 2 example config.
  Kept unchanged.
- `trader-budget/config.india.v3.example.json`: India Version 3 plan with
  hard limits and safeguards.
- `.env.example`: environment variable placeholders (`GROWW_ACCESS_TOKEN`,
  `SEC_USER_AGENT`).

## Validation

Load config through `trader_core.config`:

```python
from trader_core import config
cfg, warnings = config.load_config("trader-budget/config.india.v3.example.json")
```

Rules:

- `paper` is true by default. Any value other than a literal JSON `false`
  resolves to true with a warning. Even with `paper: false`, live order
  placement stays disabled.
- `market` must be a known profile: `us`, `india`, `crypto`, `forex`.
- `currency` must match the market currency (`USD`, `INR`, and so on).
- Limits must be non-negative numbers. `max_trades_per_day` and
  `max_orders_per_day` must be whole numbers.
- `allow_options`, `allow_margin`, `allow_short`, `allow_leverage`,
  `allow_fno` and `forced_trades` default to false and must be false in the
  Version 3 plan.
- Unknown keys are kept, so Version 3 keys pass through the base validator.

Load the Version 3 plan through `trader_core.india_v3.load_plan` to get the
stricter plan checks:

- `max_capital_inr` at most 5000
- `max_slots` 1 to 10
- `max_per_slot_inr` at most 500
- `stop_loss_pct` above 0 and at most 20
- `daily_loss_limit_inr` at most 1000
- `kill_switch_equity_inr` at least 4000 and at most the capital cap
- exchange NSE, segment CASH, product MIS, broker groww, currency INR
- `include_charges_in_allocation`, `require_session_authorization` and
  `require_execution_reconciliation` must be true
- `allow_leverage`, `allow_fno`, `allow_short`, `allow_options`,
  `allow_margin`, `forced_trades` must be false

## Version 3 plan values

| Key | Value | Meaning |
| --- | --- | --- |
| `max_capital_inr` | 5000 | Maximum capital at risk |
| `max_slots` | 10 | Maximum open positions |
| `max_per_slot_inr` | 500 | Slot cap including brokerage and taxes |
| `stop_loss_pct` | 20 | Per-position stop below entry |
| `daily_loss_limit_inr` | 1000 | Stop new entries at this daily net loss |
| `kill_switch_equity_inr` | 4000 | Block new entries below this equity |
| `entry_start` | 09:30 | Earliest IST entry time |
| `no_entries_after` | 14:30 | No new entries after this IST time |
| `flat_by` | 15:15 | Flat before broker square-off |

## Simulator config keys

`trader_core.simulator.make_config` accepts the upstream-style strategy keys
plus Version 3 keys:

- `max_per_slot`: cap per position including buy charges.
- `max_slots`: cap on open positions (combined with
  `max_concurrent_positions`).
- `max_daily_loss`: absolute daily net loss limit (overrides the percent
  limit when set).
- `min_equity_kill_switch`: block new entries when equity drops below this.
- `charge_model`: `null` for basis-point fees, or `india_intraday` for the
  Groww NSE intraday charge estimate.

## Environment variables

- `GROWW_ACCESS_TOKEN`: Groww API access token. Set it locally only. It
  expires daily at 06:00 IST.
- `SEC_USER_AGENT`: name and contact for SEC requests.

Never put real tokens or keys in config files, chat messages or commits.
