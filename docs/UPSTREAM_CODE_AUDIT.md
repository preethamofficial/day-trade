# Upstream Code Audit

Reference: `Jakeschincariol/day-trader-skill` at commit `3d0f4ef`, kept in a
separate read-only copy outside the working repository. The working project
keeps the original eleven skills and their behavior, with small, targeted
patches for India symbols.

## Method

1. Cloned the upstream repository and recorded the commit.
2. Read every `SKILL.md` and every Python tool.
3. Ran the upstream test suite as a baseline (315 tests passed before edits).
4. Tracked every change in the working tree and documented it here.

## Findings

- Each original tool is a single standard-library Python file plus a
  `SKILL.md`. Tools read and write JSON/CSV under a local `trader/` folder.
- Upstream scripts convert dots to dashes for US tickers (`BRK.B` to `BRK-B`).
  That breaks NSE symbols such as `RELIANCE.NS` and `^NSEI`.
- Time checks in upstream scripts use New York time. India needs
  `Asia/Kolkata` and the 09:15 to 15:30 IST session.
- Upstream has no broker execution code. Orders go through the user's own
  brokerage connector after explicit confirmation.
- Upstream has no shared simulator, no artifact envelope and no config
  validation layer.

## Patches to upstream scripts

Targeted, minimal changes keep NSE symbols intact:

- `trader-scanner/scan.py`: `to_yahoo` keeps a dot when the symbol already
  ends in `.NS` or starts with `^`.
- `trader-entry/entry.py`: `yahoo_symbol` keeps NSE dots and index prefixes.
- `trader-news/news.py`: `yahoo_symbol` keeps NSE dots.
- `trader-alerts/alerts.py`: `yahoo_url` keeps NSE dots.
- `trader-timemachine/timemachine.py`: `chart_url` keeps NSE dots.

US behavior is unchanged (`BRK.B` still maps to `BRK-B`), verified by tests.
The original eleven tools still run on Python 3.8.

## New code (not from upstream)

- `trader_core/` shared package.
- `trader-simulator/` and `trader-groww/` skills.
- Version 2 and Version 3 India example configs.
- Extra tests, docs, scripts and reports.

## License

Upstream is MIT. The original `LICENSE` is kept in the repository root. The
new code is released under the same MIT license.
