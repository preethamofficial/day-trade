# Troubleshooting

## Python version

- Original eleven skills: Python 3.8 or newer.
- `trader_core` and the new skills: Python 3.9 or newer (`zoneinfo`).
- On Windows Git Bash, `python3` may not exist. Use `python`.

Check: `python --version`.

## Yahoo returns no data or rate limits

- India commands show `DATA_UNAVAILABLE` and no price. Do not guess a price.
- Retry later; the fetcher retries once on HTTP 429 and 5xx.
- Verify against your broker.
- Symbols must keep the NSE dot (`RELIANCE.NS`). Indices start with `^`.
- Use `--offline FILE` to test without network access.

## "not a trading day"

The India profile treats Monday to Friday as trading days. It has no holiday
calendar. Pass `market_holidays` in config when needed.

## Groww token errors

- `GROWW_AUTH_ERROR` or HTTP 401/403: the token is missing or expired.
  Generate a new token and set `GROWW_ACCESS_TOKEN` locally.
- Tokens expire daily at 06:00 IST.
- `GROWW_RATE_LIMIT`: wait and retry.
- `GROWW_BLOCKED`: the client refused a non-GET method or a path outside the
  read-only allowlist. This is expected. Live orders stay disabled.
- Never paste the token into chat or commit it.

## Simulator problems

- `max() arg is an empty sequence`: old bug with short candle history; fixed
  by skipping the previous-window breakout check until enough bars exist.
- `insufficient virtual cash or size below lot`: lower the price, raise cash
  or reduce `lot_size`.
- `SimError: not enough sessions`: the walk-forward split needs at least
  train + validation + test sessions.
- Version 3 caps: `max_per_slot` includes estimated buy charges, so the
  share count can be lower than the slot cap divided by price.
- No trades at all: check `kill_switch`, `min_equity_kill_switch`,
  `max_daily_loss`, data freshness and the entry window.

## Version 3 plan rejected

`validate-plan` rejects any value outside the hard limits. Common causes:
setting `kill_switch_equity_inr` below 4000, `max_slots` above 10,
`stop_loss_pct` above 20, `daily_loss_limit_inr` above 1000,
`max_per_slot_inr` above 500, `max_capital_inr` above 5000, or setting a
forbidden flag such as `allow_fno`, `allow_leverage` or `forced_trades`.

## Reconciliation shows UNVERIFIED or PENDING

- `PENDING`: the broker has not returned trade rows yet. Wait and fetch
  again. No fill is assumed.
- `UNVERIFIED`: the broker order says executed but no trade rows exist.
  Check the Groww app or contract note; do not count it as filled.
- `PARTIAL` or `OVERFILL`: filled quantity differs from the plan.
- Unplanned orders or trades: broker activity with no matching planned
  order. Review before continuing.

## Tests

Run from the repository root:

```bash
python -m pytest tests -q
python -m unittest discover -s tests
```

Run `bash scripts/smoke_check.sh` (or `scripts/smoke_check.ps1` on
PowerShell) for an offline, paper-only check.

## Em dashes and repo checks

Project text files must not contain em dashes except fixtures. To fix a
failure, replace the dash with a comma, colon or short sentence.
