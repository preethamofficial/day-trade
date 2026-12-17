# US Market Guide

The original eleven skills target US equities with a New York session.

## Session and symbols

- Timezone: `America/New_York` with daylight saving.
- Regular session: 09:30 to 16:00 ET.
- Symbols use dots for share classes (`BRK.B`). Yahoo URLs use dashes
  (`BRK-B`); the upstream conversion is unchanged.
- Prices and limits print in USD.

## Daily flow

```bash
python3 trader-scanner/scan.py universe
python3 trader-scanner/scan.py orb --at 10:15
python3 trader-news/news.py --tickers TSLA --hours 12
python3 trader-entry/entry.py check TSLA --setup orb
python3 trader-exit/exit.py plan --stop or-mid --target 1R --write
python3 trader-timemachine/timemachine.py run --write
python3 trader-budget/size.py --write
python3 trader-risk/check.py
python3 trader-broker/ticket.py show
python3 trader-alerts/alerts.py add --from-plan
```

## Paper simulator on US candles

```bash
python3 trader-simulator/sim.py run --candles us-candles.json --market us --starting-cash 5000
```

Use `trader-budget/config.example.json` for US limits. Paper is the default.

## Broker path

US orders go through the user's brokerage connector (Alpaca paper account by
default) only after the full workflow chain passes, and only after the user
types `yes` for that exact order. The order gates are described in
`docs/SECURITY_AND_ORDER_SAFETY.md`.

## Data caveats

- Yahoo Finance data is free and unofficial.
- SEC tools need a user agent with contact information in
  `SEC_USER_AGENT` or config.
- A stop order can fill past its price in a fast market or across a gap.
- Pattern day trader rules: FINRA removed the $25,000 minimum on June 4, 2026
  with a phase-in period, so the old rule may still apply at some brokers.
  Set `pdt_guard` if needed.

Not financial advice. Most day traders lose money.
