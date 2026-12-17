# Dependency and Data Source Audit

## Dependencies

- Original eleven skills: Python 3.8 or newer, standard library only.
  Nothing to install.
- New shared package `trader_core`: Python 3.9 or newer, standard library
  only (`zoneinfo`, `urllib`, `json`, `csv`, `datetime`).
- Tests: `unittest` from the standard library, and `pytest` for the test
  runner used by the smoke check. No other third-party packages.
- No package installs, no lock files, no compiled extensions.

## Data sources

| Source | Used by | Cost | Notes |
| --- | --- | --- | --- |
| Yahoo Finance chart and spark endpoints | scanner, entry, news, alerts, timemachine, `trader_core.india` | Free | Unofficial, may lag, rate-limit or change. Every India result shows source, time and an unofficial warning. |
| Nasdaq Trader symbol lists | scanner universe | Free | US symbol universe. |
| SEC EDGAR | news filings, analyst facts | Free | Requires a user agent with contact info via `SEC_USER_AGENT` or config. |
| House Clerk disclosures | pelosi tracker | Free | Public PTR filings. |
| Groww Trading API | `trader-groww` | Broker account | Read-only GET endpoints only. Token from `GROWW_ACCESS_TOKEN`, never stored or logged. |
| Local candles file | `trader-simulator` | Local | Fixture or user-supplied OHLCV JSON. |

## Data rules

- Every quote and scan shows its source and data time. Missing data returns
  `DATA_UNAVAILABLE`; stale data returns `DATA_STALE`. Prices are never
  invented.
- Yahoo NSE data is free and unofficial. Check anything that matters against
  your broker before acting on it.
- Groww access tokens expire daily at 06:00 IST. Put the new token in the
  local environment variable `GROWW_ACCESS_TOKEN`; never paste tokens into
  chat, commits or files.
- The simulator never calls any network endpoint. The Groww client sends GET
  requests to an allowlist and refuses everything else.
- Charges in `trader_core/charges.py` come from Groww's published NSE equity
  schedule checked on 2026-12-16. Treat them as estimates; the contract note
  is final.

## Privacy and secrets

- `.env.example` holds placeholders only.
- `.gitignore` excludes `.env`, token files and local `trader/` output.
- `workspace.redact_secrets` strips tokens, keys, passwords and bearer values
  before logging or saving.
