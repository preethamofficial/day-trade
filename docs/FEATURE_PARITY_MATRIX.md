# Feature Parity Matrix

Legend: Y = present and tested, N/A = out of scope, New = not in upstream.

| Feature | Upstream | This project | Notes |
| --- | --- | --- | --- |
| Chart scanner | Y | Y | NSE dot patch added |
| News monitor | Y | Y | NSE dot patch added |
| Entry timer | Y | Y | NSE dot patch added |
| Exit planner | Y | Y | |
| Time machine | Y | Y | NSE dot patch added |
| Risk manager | Y | Y | |
| Budget manager | Y | Y | Version 2 and Version 3 India configs |
| Order executor | Y | Y | Paper default, three gates, `yes` required |
| Price alerts | Y | Y | NSE dot patch added |
| Earnings analyst | Y | Y | US/SEC only |
| Pelosi tracker | Y | Y | US only |
| Local paper simulator | N/A | New | `trader-simulator`, virtual broker, reports, walk-forward |
| Groww read-only connector | N/A | New | `trader-groww`, GET allowlist, no order methods |
| Groww order preview | N/A | New | Never sends, all gates false |
| India NSE profile | N/A | New | IST, 09:15 to 15:30, rupees, dot symbols |
| India quote, daily scan, ORB CLI | N/A | New | `python -m trader_core.india` |
| Artifact envelope and staleness checks | N/A | New | `trader_core.workspace` |
| Config validation with paper default | N/A | New | `trader_core.config` |
| Workflow pipeline gate | N/A | New | `trader_core.workflow` |
| NSE charges estimate | N/A | New | `trader_core.charges` |
| India Version 3 plan and guards | N/A | New | `trader_core.india_v3`, `docs/INDIA_TRADING_PLAN_V3.md` |
| Session authorization record | N/A | New | One date only, never live |
| Execution reconciliation | N/A | New | Broker trade rows only, no assumed fills |
| Daily net P&L report | N/A | New | Includes brokerage and taxes |
| Live order placement | N | N | Disabled pending compliance review |
| Options, margin, short, leverage | N | N | Must stay false |
| US SEC and House Clerk data | Y | Y | Unchanged |

## Compatibility

- Original eleven skill scripts stay Python 3.8 compatible.
- `trader_core` and the two new skill CLIs need Python 3.9 or newer.
- Existing upstream JSON, CSV and CLI flags are unchanged.
