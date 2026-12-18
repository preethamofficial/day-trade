# Production Readiness Audit

Original audit date: 2026-12-18
Remediation date: 2026-12-18
Commit audited: c48ca08 plus the hardening changes listed in this document.
Scope: backend (FastAPI), frontend (React), database, broker adapters, risk engine, paper execution, planner, automation worker and deployment files.
No real broker order was placed. No broker account was connected. All checks used local code, mocks, tests and the public official documentation of Groww and Angel One.

## Summary

All critical and high-priority items from the first audit are fixed or reduced to operational limits that are documented and tested. The platform is ready for production as a paper-only application behind a TLS reverse proxy with one database.

It is not ready for real-money trading. Live broker responses are unverified and live order code stays disabled.

Hard limits are preserved and tested: INR 5,000 total capital, INR 500 per slot including estimated charges, 10 open positions, 20 percent stop loss, INR 1,000 daily loss limit and INR 4,000 kill-switch floor.

## Critical Issues

None open.

### C1. Multi-process duplicate execution (FIXED)
- File: `backend/database/locks.py`, `backend/execution/engine.py`, `backend/database/models.py`.
- Added table `execution_locks` and database lease helpers `acquire_db_lock` and `release_db_lock`. One atomic `INSERT ... ON CONFLICT ... DO UPDATE ... WHERE expired` statement elects the owner.
- Every trading engine operation (session authorize and revoke, scan, approve, reject, submit, monitor, tick, pause, resume, stop, emergency stop, reset) now takes a per-user database lease `engine:user:<id>` plus the local re-entrant lock. Nested calls reuse the outer lease.
- The engine commits the transaction before releasing the lease, so the next owner sees every new order, position, execution and audit row. Pending setup writes are committed before the lease is taken, which avoids a self-blocked SQLite write lock.
- New databases also get the partial unique index `uq_active_order_per_user_symbol` on active orders. The unique keys on `positions.open_key` and `orders.idempotency_key` remain.
- Existing databases need one manual statement:
  `CREATE UNIQUE INDEX IF NOT EXISTS uq_active_order_per_user_symbol ON orders (user_id, symbol) WHERE status IN ('pending', 'submitted', 'partial');`
- A stale lease from a crashed process is taken over after `TRADER_EXECUTION_LOCK_TTL_SECONDS` (default 300 seconds). A busy lease returns API error `ENGINE_BUSY` (409) and is skipped by the worker.
- Independent tests in `tests/test_webapp_production_hardening.py`: second process gets `ENGINE_BUSY`; expired lease takeover works; two simultaneous approvals of one proposal create exactly one order, one execution and one position; two simultaneous orders for one symbol create exactly one order; 12 simultaneous entries for different symbols create exactly 10 filled orders and 10 open positions, each position value at or below INR 500 and total value at or below INR 5,000.

### C2. Broker tokens in uvicorn access logs (FIXED in first audit)
- `install_log_redaction` in `backend/auth/security.py` now covers the root logger, uvicorn loggers, fastapi, every registered logger and all their handlers. A manual check confirmed tokens in the Angel One callback query string are redacted.

## High-Priority Issues

### H1. Angel One quote field name (FIXED in first audit)
- `getLtpData` now sends `tradingsymbol` as documented. Covered by `test_quote_request_uses_documented_angel_one_field`.

### H2. Wrong environment variable names (FIXED in first audit)
- `.env.example` and `docs/DEPLOYMENT.md` now use the names the code reads.

### H3. Dependency manifest (FIXED)
- Added `backend/requirements.txt` with pinned versions: fastapi 0.115.14, uvicorn 0.52.0, SQLAlchemy 2.0.51, bcrypt 4.0.1, PyJWT 2.13.0, cryptography 50.0.1, pydantic 2.13.4.
- Added `backend/requirements-dev.txt` with pytest 9.1.1 and httpx 0.28.1.
- The files sit under `backend/` because `tests/test_repo.py` fixes the allowed top-level folder list. `frontend/package-lock.json` is tracked in Git.

### H4. Production cookies, keys and HTTPS (FIXED)
- `Settings.validate_production` runs at startup. With `TRADER_ENV=production`, startup fails if `APP_SECRET_KEY` is missing, `APP_ENCRYPTION_KEY` is missing or not a valid Fernet key, `TRADER_COOKIE_SECURE` is false, or SameSite is not `lax` or `strict`.
- Production defaults to secure cookies when `TRADER_COOKIE_SECURE` is not set.
- Middleware rejects non-HTTPS `/api/` requests with `400 HTTPS_REQUIRED` (health stays reachable), redirects non-HTTPS page requests to `https://` with status 308, accepts `X-Forwarded-Proto: https` from the TLS proxy, and sends `Strict-Transport-Security: max-age=31536000; includeSubDomains`.
- Test `test_production_enforces_https_hsts_and_secure_cookies` checks secure and HttpOnly cookies over HTTPS, HSTS, HTTP rejection and redirect. Test `test_production_defaults_to_secure_cookies_and_requires_explicit_keys` checks startup failures.

### H5. Shared rate limiting (FIXED)
- Replaced the in-memory limiter in the app with `DatabaseRateLimiter` in `backend/auth/rate_limit.py`. Counters live in table `rate_limit_buckets` with a unique key on (bucket key, identity, window start). Each request performs one atomic upsert and reads the count in the same transaction, then raises `RATE_LIMITED` when above the limit.
- Database errors fail closed with `RATE_LIMITED` instead of disabling limits. Old buckets are cleaned up periodically.
- Test `test_login_limit_is_shared_across_two_app_instances` sends login attempts through two separate app instances on one database and confirms the 11th attempt is limited.
- Residual limit: identity is still the socket client IP. Behind a proxy, add trusted forwarded-header handling in a later change.

### H6. Database concurrency (IMPROVED)
- SQLite connections use a 30 second busy timeout, `PRAGMA busy_timeout=30000`, WAL journal mode and `PRAGMA synchronous=NORMAL` for file databases.
- Trading operations serialize through the database lease and commit before lease release.
- Residual limit: SQLite still allows one writer. Use PostgreSQL through `TRADER_DATABASE_URL` for many users. No migration tool exists yet.

### H7. Single automation worker (FIXED)
- `AutomationWorker` takes the database lease `automation:worker` before every tick. A second process gets `worker_lease_busy` and makes no changes.
- The lease has a 120 second minimum lifetime and is released after the tick. If a worker crashes, the lease expires and another worker can take over.
- Worker statistics track ticks, errors, busy skips, last tick time, last duration and last safe error text. The worker logs safe error messages with redaction.
- Per-user execution leases also prevent duplicate orders even if two ticks overlap.
- Test `test_only_one_worker_can_tick_an_active_session` holds the lease in a second owner, confirms zero orders and a busy result, releases it, then confirms a tick places an order and health reports the statistics.
- Test `test_restart_disarms_active_session_and_clears_locks` restarts the app on the same database, confirms the active session is revoked with `APP_RESTART`, locks are clear, and a tick returns `no_session`.

### H8. Live broker behavior is unverified (OPEN, live orders disabled)
- Broker adapter tests still use fake transports. No call was made to Groww or Angel One.
- Live order methods exist in both adapters behind `allow_live_orders`, `TRADER_LIVE_EXECUTION_ENABLED` and `TRADER_COMPLIANCE_APPROVED`. No route or engine path calls them; both environment flags default to false.
- Required before any real-money step: verify read-only calls with real accounts, test broker-side error payloads, and remove or hard-lock the unused live order methods.

### H9. Open positions depend on live market data to exit (OPEN, design limit)
- Stops and targets are checked by software on monitor or worker ticks. If the broker disconnects, the token expires or quotes go stale, no exit is sent and the monitor reports a warning. This is paper-only, so no real money is at risk.
- Broker-side stops or an independent always-on monitor are required before live trading.

### H10. Emergency stop freezes instead of closing positions (OPEN, documented behavior)
- Emergency stop blocks new entries and exits, cancels open paper orders, expires proposals and revokes sessions. Open positions are not sold automatically. The UI and API response say this clearly.

## Medium-Priority Issues

### M1. CSRF design
- Double-submit cookie compared with `X-CSRF-Token`; login and register are exempt; Origin check runs only when an Origin header is present. SameSite Lax and JSON-only bodies reduce the risk. Suggested: require Origin or Referer on all state-changing API calls, or bind the token to the login session.

### M2. Account lifecycle
- No password change, password reset, email verification or MFA. Password rule is length only. Login failures are rate limited per IP, not per account. Suggested: add password change and reset, revoke-all-sessions, and account-level lockout.

### M3. Multiple active session rows
- Authorizing a new session does not revoke the older active session row. Only the newest session is used for trading. Suggested: revoke older active rows inside `authorize_session`.

### M4. Groww endpoint allowlist and static IP note
- `/v1/order/detail/`, `/v1/live-data/ohlc` and `/v1/order/status/reference/` are allowlisted but not confirmed in the current official docs. `static_ip_required` is still reported false while Groww's guide says a static IP is mandatory for API order placement. Neither affects read-only data or paper trading.

### M5. Planner calculations (IMPROVED)
- File: `backend/risk/planner.py`.
- Money per trade now reserves the buy value after slippage, buy charges and sell charges at the planned stop, matching `allocate_slot`. Per trade outlay is checked against the budget after rounding.
- `totals.total_outlay_inr` now equals per-trade outlay times trades, and `totals.total_budget_inr` shows the planned budget before charges.
- Worst case is capped by the smaller of the daily loss limit and the distance from capital to the kill-switch floor. Example: capital 5000, drawdown 10 percent gives a floor of 4500 and a worst loss cap of 500, so ending equity equals 4500. `worst_case_loss_cap_inr` shows the cap used.
- Added `per_trade.meets_min_reward_risk`. When reward-to-risk after charges is below the configured minimum, a note explains that the engine will block those entries. When expected value is negative, a note says so. The frontend shows a warning banner and the reserved exit charges and total reserved rows.
- The worst-case label no longer implies the daily limit guarantees the loss. Notes say a gap, slippage or delayed exit can cause a larger loss, and limits do not close positions.
- Test `test_plan_budget_reserves_exit_charges_and_caps_worst_case` checks the budget arithmetic, reward-to-risk warning, negative expected value note and kill-switch cap.

### M6. Daily P&L accounting
- Daily loss uses net P&L including unrealized losses, which is conservative. `create_snapshot` still uses real UTC instead of the injected clock, which affects only testing with shifted clocks.

### M7. Paper fill model limits
- Fixed 5 bps adverse slippage, no explicit gap or liquidity model. Stops trigger on the last quote and fill at that quote minus slippage. Charges use one dated Groww MIS schedule checked against comments and arithmetic, not a contract note. Auto square-off fee is excluded.
- Partial fills exist in `paper.py`; `fill_ratio` defaults to 1.0 in normal trading.

### M8. Monitoring (IMPROVED)
- `/api/health` now reports database check status, environment, rate limiter type and automation worker statistics: enabled, running, interval, ticks, errors, busy skips, last tick time, last error text and last duration.
- Worker logs one info line when it processes users or skips on a busy lease, and warnings with redacted messages on errors.
- Residual: no external metrics, alerting, tracing or retention limits for snapshots, activity and audit rows.

### M9. Simulator labeling
- Simulator provider marks every quote, market state and analysis with `simulator` and `simulated`. Daily reports now say simulated market data in simulator mode. Order rows always say `paper-simulator`.

## Verified Functionality

### Security
- Passwords: bcrypt cost 12, 10 to 256 characters, dummy check for unknown emails.
- Sessions: JWT HS256 with issuer and expiry, database `jti` check, server-side revocation on logout, expiry against the server clock. Session expiry and restart disarm tested.
- Cookies: HttpOnly session cookie, SameSite Lax, Secure required in production and defaulted on. CSRF double-submit token on state-changing API requests.
- Broker tokens: Fernet encryption at rest, never returned by serializers, decrypted only for adapter use, redacted in audit and logs.
- Authorization: every trading, config, report, broker and audit route requires a signed-in user; all queries filter by user id; ownership checks on proposals, sessions, reports and broker connections.
- Input and output safety: strict Pydantic models, 2 MB body limit, safe validation errors, CSP and security headers, redaction filters.
- Shared database rate limiter with fail-closed behavior. Tests confirm cross-instance limits.
- Git history check: no committed `.env`, keys, tokens or database files; `.gitignore` covers runtime data and build output.

### Trading risk (hard limits preserved)
- Capital: 4000 to 5000 INR, blocked from changing while positions are open or after orders today.
- Slot cap: quantity sized so buy value plus buy charges plus sell charges at stop is at most `max_per_slot_inr`, maximum 500. Re-checked at submission with slippage.
- Positions: hard maximum 10 slots, enforced in config validation, sizing, discovery, risk checks and database state. The concurrent entries test stops at exactly 10.
- Stop loss: hard maximum 20 percent, checked in policy and per order.
- Daily loss: hard maximum 1000 INR, blocks new entries on mark-to-market breach; session loss budget can be stricter.
- Kill switch: floor derived from drawdown and required to be at least 4000 INR; 25 percent drawdown rejected. New planner cap matches the floor.
- Duplicate prevention: active order per user and symbol, open position per symbol, open proposal per symbol, unique idempotency key, unique open position key, database partial unique index.
- Partial fills and rejected orders: supported and stored with audit rows.
- Gap and slippage behavior: adverse paper slippage; stop exits at the current quote.
- Emergency stop and restart behavior: blocks orders, cancels open paper orders, expires proposals, revokes sessions, requires typed RESET, and restart revokes all active sessions before the worker starts.
- Modes A, B and C rules unchanged. No leverage, FNO, shorting, options, margin or forced trades.

### Automation
- The loop ticks every 15 seconds by default (minimum 5) and ticks active unexpired sessions only.
- Only one worker process holds the `automation:worker` lease per tick. A busy lease skips the tick with no writes.
- Expired sessions are marked expired and cannot place new orders.
- Simulator requires simulation mode and the simulator broker key; labels are set in provider, engine status, analysis and reports.
- Live submission cannot activate from the UI or API. No route or engine path calls broker order methods. Both live flags default to false.

### Broker integrations (documentation comparison, no live calls)
- Groww: base URL, headers and 06:00 IST token expiry match official docs. Verified paths: user detail, holdings, positions, margins, order list, order trades, LTP, quote, historical candles. Order create and cancel paths match docs but are disabled. No documented REST token revoke; logout returns false and UI tells the user to revoke on Groww. Unverified: order detail, ohlc, status by reference, static IP flag, live response shapes.
- Angel One: publisher login redirect and fields match official docs. Verified paths: profile, holdings, positions, RMS, order book, trade book, LTP, candles, place, cancel, logout. Fixed LTP field is `tradingsymbol`. Token expiry 23:59:59 IST matches docs. Unverified: live responses, `uniqueorderid` field, static IP behavior, instrument master download.
- No live trading is claimed or enabled.

### Financial calculations (independent manual check)
- Buy charges on 500 INR: brokerage 5.00, stamp duty 0.02, exchange 0.01, GST 0.90, total 5.93.
- Slot at price 100: 4 shares, buy 400, buy charges 5.93, sell charges at stop 80 on 320 = 5.99, total outlay 411.92, inside 500. A 5th share exceeds the cap.
- Slot at price 300: 1 share, outlay 311.89, allowed.
- Planner default: worst loss capped by the smaller of the daily limit and the kill floor; with drawdown 10 percent the cap is 500 and ending equity is 4500. Per trade outlay stays at or below budget after reserving exit charges.
- Paper accounting: buys debit value plus charges, sells credit value minus charges, realized gross equals price change times quantity, charges accumulate by day and cumulative, equity equals cash plus marked positions, net P&L equals realized gross minus day charges plus unrealized. Daily reports separate actual and estimated charges.

### Deployment
- Environment variables are documented in `.env.example` with the real names; `docs/DEPLOYMENT.md` has the production checklist.
- Pinned manifests: `backend/requirements.txt` and `backend/requirements-dev.txt`. `frontend/package-lock.json` is tracked.
- Database persistence: SQLite file in `TRADER_DATA_DIR`, foreign keys on, WAL, busy timeout 30 seconds, synchronous NORMAL. Tables created on start. Manual index needed for old databases.
- Worker lifecycle: daemon thread in app lifespan, stops with a 2 second join; lease released per tick; restart disarms sessions.
- Production configuration: HTTPS enforcement, HSTS, secure cookie defaults, required explicit keys, health monitoring fields.
- Logging: redaction on all loggers and handlers; worker safe errors; health monitoring.

## Test Results After All Fixes

- Backend: `python -m pytest -q` -> 459 passed.
- Frontend: `npm test` -> 7 passed.
- Frontend production build: `npm run build` -> passed, `dist/assets/index-BCQVkcUN.js` and `index-CZ6ce4LE.css`.
- New regression file `tests/test_webapp_production_hardening.py`: 10 tests passed covering production settings, HTTPS and secure cookies, shared rate limits across app instances, lock busy and stale recovery, simultaneous approval, simultaneous duplicate orders, 12 simultaneous entries with 10 slot and capital caps, single worker lease, health monitoring, restart disarm with lock cleanup, and planner budget and kill-switch caps.

## Unverified Functionality

- Any real Groww or Angel One API call.
- Live order placement or cancellation.
- Real NSE holidays and partial trading days; holidays are marked not configured.
- Real broker token expiry boundaries and rate-limit payloads.
- SQLite under sustained multi-client load beyond the test suite; PostgreSQL path untested.
- Groww order schema and static IP enforcement.
- Angel One `uniqueorderid`, static IP enforcement and instrument master download.
- Frontend rendering was not rechecked in a browser in this round; tests and production build passed.

## Required Fixes Before Real-Money Trading (not planned now)

1. Verify both brokers with real read-only accounts and documented sandbox flows.
2. Remove or hard-lock unused broker order methods and add a test that the web app cannot call them.
3. Add broker-side stops or an always-on monitor, and define behavior for token expiry and disconnects with open positions.
4. Reconcile real broker charges, fills, partial fills and rejections with the paper simulator.
5. Complete compliance review before changing either live flag.

## Recommended Next Improvements (paper-only production)

1. Trusted proxy handling for client IP in rate limits and per-account login throttling.
2. Password change, reset, revoke-all-sessions and email verification.
3. Revoke older active sessions on new authorization.
4. Clean up unverified Groww allowlist entries and correct the Groww static IP flag.
5. PostgreSQL migration tool, external metrics and alerting, retention limits for snapshots and audit rows.
6. Require Origin or Referer on state-changing routes or bind CSRF tokens to the session.

## Final Readiness Assessment

**Verdict: ready for production as a paper-only application on a single database behind a TLS reverse proxy. Not ready for real-money trading.**

Critical issues: all resolved and tested with concurrent threads, separate database sessions and app restarts. High-priority production issues: resolved except live broker verification, which is not needed while live orders stay disabled and prevents any live-trading claim. Preserve the manual index migration for existing databases, keep TLS at the proxy with `TRADER_ENV=production`, and keep both live flags false.
