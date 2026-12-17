# India Trading Plan Version 3

Status: configuration, guards, paper simulator support and reconciliation
tools are implemented. Live order placement stays disabled. This is not
financial advice and not a recommendation.

Version 2 file `trader-budget/config.india.example.json` stays unchanged.
The Version 3 plan lives in
`trader-budget/config.india.v3.example.json` and in code under
`trader_core.india_v3` and `trader_core.charges`.

## Limits

| Rule | Value |
| --- | --- |
| Maximum capital | INR 5,000 |
| Maximum slots (open positions) | 10 |
| Maximum per slot | INR 500, including brokerage and taxes |
| Per-position stop-loss | 20 percent below entry |
| Daily portfolio loss limit | INR 1,000 net |
| Kill switch | block new entries when equity is below INR 4,000 |
| Market | NSE cash equities only |
| Broker | Groww |
| Product | MIS intraday |
| Entry window | 09:30 to 14:30 IST |
| Flat by | 15:15 IST |

## Safeguards

- No forced trades. The plan never opens a trade just to use a slot.
- No leverage, no F&O, no short selling, no options, no margin. The
  validator rejects any of these.
- Brokerage and taxes are included in allocation. `allocate_slot` reserves
  the buy charges and the estimated sell charges at the planned stop, so a
  slot's total outlay never exceeds INR 500.
- Per-position stops. Each slot gets a stop at 20 percent below entry and
  the planned maximum loss is reported with the allocation.
- Daily loss limit. At a net loss of INR 1,000, new entries stop. Open
  positions keep their own stops.
- Kill switch. Equity below INR 4,000 blocks new entries.
- Explicit session authorization. `SessionAuthorization` needs the user to
  type `yes` for one named session date, with a capital and loss cap. It
  never auto-renews and never enables live orders.
- Reconcile actual Groww executions. `reconcile_executions` matches planned
  orders to Groww orders and trade rows. Only broker trade rows count as
  fills. A broker order marked executed without trade rows is `UNVERIFIED`
  with zero filled quantity. Unplanned orders and trades are listed.
- Daily net P&L report. `daily_net_pnl_report` reports gross P&L, brokerage
  and taxes, net P&L, ending equity, limit usage and reconciliation flags.

## Allocation example

Price 100, equity 5000, cash 5000, one symbol, slot cap 500:

- 5 shares cost 500 before charges, which exceeds the cap.
- 4 shares cost 400. Buy charges are about 5.93 and the sell estimate at
  the stop (price 80) is about 5.02. Total outlay is about 410.95, inside
  500.
- Stop price is 80.00. Planned maximum loss is about 90.95 (20 per share
  on 4 shares plus round-trip charges).

## Charges

`trader_core.charges` estimates Groww's NSE equity charges checked on
2026-12-16.

Intraday (MIS):

- Brokerage: lower of INR 20 or 0.1 percent of turnover per order. When
  that is below INR 5, the lower of INR 5 or 2.5 percent of turnover.
- STT: 0.025 percent on sell only.
- Stamp duty: 0.003 percent on buy only.
- NSE transaction: 0.00297 percent both sides.
- IPFT: 0.0001 percent both sides.
- SEBI: 0.0001 percent both sides.
- GST: 18 percent on brokerage, transaction, IPFT and SEBI.
- DP charges: none for intraday.

Delivery (CNC) rates are also included in the module, with STT on both
sides and DP charges on sell.

Not included: Groww's auto square-off fee (charged if the broker closes an
MIS position for you), demat AMC and any plan discounts. The contract note
is final.

## Commands

```bash
python -m trader_core.india_v3 validate-plan --plan trader-budget/config.india.v3.example.json
python -m trader_core.india_v3 allocate --plan trader-budget/config.india.v3.example.json \
  --symbol RELIANCE.NS --price 100 --equity 5000 --cash 5000 --json
python -m trader_core.india_v3 authorize --date 2026-10-19 --typed yes --by "Your Name"
python -m trader_core.india_v3 reconcile --plan-orders planned.json \
  --groww-orders orders.json --groww-trades trades.json --json
python -m trader_core.india_v3 report --plan trader-budget/config.india.v3.example.json \
  --day 2026-10-19 --starting-equity 5000 --plan-orders planned.json \
  --groww-orders orders.json --groww-trades trades.json --write trader/reports/v3-day.json
```

## Simulator

The paper simulator supports the Version 3 limits:

- `max_per_slot`: cap per position including buy charges.
- `max_slots`: cap open positions.
- `max_daily_loss`: absolute daily net loss limit.
- `min_equity_kill_switch`: block new entries below this equity.
- `charge_model: "india_intraday"`: use the Groww charge estimate.

Example config block:

```json
{
  "market": "india",
  "starting_cash": 5000,
  "max_per_slot": 500,
  "max_slots": 10,
  "max_daily_loss": 1000,
  "min_equity_kill_switch": 4000,
  "stop_pct": 20,
  "charge_model": "india_intraday"
}
```

## What is not enabled

- Live orders. The compliance checklist in
  `docs/INDIA_ALGO_COMPLIANCE_CHECK.md` must pass first, and any live order
  still needs the three order gates and an explicit user `yes`.
- Autonomous real-money automation. The session authorization record and
  bounded plan are in place, but order execution remains disabled by code.
