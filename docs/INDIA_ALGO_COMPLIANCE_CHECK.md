# India Algorithm Trading Compliance Check

Status: review required before any live order flow. Live order placement is
disabled in code.

This is an engineering checklist, not legal advice. Consult a qualified
professional and your broker before automating real-money orders in India.

## Regulatory context

- SEBI regulates algorithmic trading by retail investors in Indian markets.
  Retail algo access generally requires the order flow to be routed through
  a SEBI-registered broker's approved API, with the broker responsible for
  the algo, token and risk controls.
- SEBI has published framework updates for retail algorithmic trading,
  including rules on algo providers, registration of algos with exchanges
  and broker approval. Confirm the current circulars and your broker's
  policy before use.
- Exchange rules (NSE and BSE) cover order rate limits, price bands,
  market hours and investor protection. Groww's API terms and rate limits
  also apply.
- Tax rules (STT, stamp duty, GST) and broker charges can change. Contract
  notes are final.

## Engineering checklist

| Item | Status |
| --- | --- |
| Live order placement disabled by default | Done (`GrowwBlockedError`) |
| Read-only Groww client on GET allowlist | Done |
| Order preview never sends | Done (`sent: False`, all gates false) |
| Paper simulator is the default execution environment | Done |
| Three order gates: risk PASS, typed `yes`, broker approval | Done |
| Version 3 hard limits in config validation | Done |
| No leverage, no F&O, no short selling, no forced trades | Done |
| Explicit one-session authorization record | Done |
| Reconcile actual broker executions, never assume fills | Done |
| Daily net P&L report with brokerage and taxes | Done |
| Token stored in env var only, daily expiry handled | Done |
| Broker agreement and API terms reviewed for algo use | Open (user/broker) |
| Algo registered/approved as required by broker and exchange | Open (user/broker) |
| Static IP or other broker requirements met | Open (user/broker) |
| Applicable SEBI circulars checked for current date | Open (user) |
| Tax treatment confirmed with a professional | Open (user) |

## Go-live conditions (all must be true)

1. Broker confirms in writing that API-based automated order flow is allowed
   for this account and that required approvals are in place.
2. Applicable SEBI and exchange requirements are met.
3. Order placement is implemented behind the existing three gates and an
   explicit session authorization.
4. Kill switch, daily loss limit, per-slot cap and stop-loss checks are
   verified against live broker responses in paper or simulation mode first.
5. Reconciliation from broker trade rows is verified.
6. The change is reviewed and tested, and the user gives explicit approval
   for any live order.

Until then, the project must stay in paper mode or read-only mode.

## Sources to verify

- SEBI website: circulars on retail algorithmic trading.
- NSE and BSE: exchange circulars on algorithmic trading.
- Groww Trade API docs: https://groww.in/trade-api/docs (checked
  2026-12-16 for endpoint paths, auth headers and token expiry).
- Your broker's API agreement and risk disclosure.
