# Backtest and Simulation Methodology

## Engine rules

- Decisions use closed candles only. A breakout on bar `i` fills at bar `i+1`
  open, never at the signal close.
- A breakout is a close above the highest high of the prior `N` bars, with
  the prior bar's close at or below the high of the window before that.
- Stop is checked before target inside one bar (conservative).
- A gap through the stop fills at the bar open; a gap through the target
  fills at the bar open.
- Fees and slippage apply on both sides. Slippage moves buy fills up and sell
  fills down.
- The simulator is fully deterministic for the same candles and config.

## Limits enforced

- `max_daily_loss_pct` (percent of day-start equity) or `max_daily_loss`
  (absolute): block new entries, keep managing open positions.
- `max_daily_drawdown_pct`: block new entries.
- `max_trades_per_day`: cap new entries.
- `max_concurrent_positions` and `max_slots`: cap open positions.
- `max_per_slot`: cap one position including buy charges.
- `cooldown_bars_after_loss`: pause new entries after a losing exit.
- `entry_start`, `eod_flat_time`, `no_trade_windows`: time rules.
- `kill_switch` and `min_equity_kill_switch`: block new entries.
- `max_data_age_seconds`: block entries on stale candles.

Blocked and skipped decisions are recorded with timestamp, symbol, reason,
price and rule version.

## Version 3 charge model

Set `charge_model` to `india_intraday` to use `trader_core.charges`. Each
order gets Groww's estimated NSE intraday brokerage, STT (sell), stamp duty
(buy), exchange transaction charge, IPFT, SEBI fee and GST. The sell side
estimate at the planned stop is reserved inside the slot cap by
`india_v3.allocate_slot`.

Limitations:

- The model does not include Groww's auto square-off fee, demat AMC or plan
  discounts.
- A stop is a plan, not a guarantee. Slippage can make the realized loss
  larger than the planned stop loss.

## Walk-forward testing

`simulator.walk_forward(candles, config, train, validation, test)` splits
sessions in chronological order.

- Train and validation are in sample.
- Test is out of sample and must not be used for tuning.
- Nothing is fitted automatically; rules stay fixed.
- The out-of-sample summary is reported separately.

## Reporting

Daily reports include mode, market, currency, starting and ending equity,
gross and net P&L, fees, unrealized P&L, trade count, win rate, average win
and loss, profit factor, expectancy, max drawdown, limit usage, blocked and
skipped counts, stale data incidents, best and worst trade, and a
reconciliation check between cash and closed trades.

A trade count under 30 is marked as not statistically meaningful. Small
samples do not prove an edge. A simulation is not a prediction and not
financial advice.
