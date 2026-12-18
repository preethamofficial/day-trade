# Deployment

1. Copy `.env.example` values into your environment. The names in `.env.example` match the code.
2. Install pinned backend dependencies: `pip install -r backend/requirements.txt`. For tests use `pip install -r backend/requirements-dev.txt`.
3. Build the frontend: `cd frontend && npm ci && npm run build`.
4. Run the backend: `python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`.
5. The backend serves `frontend/dist` when it exists.

Production checklist:
- Set `TRADER_ENV=production`. Startup fails unless `APP_SECRET_KEY` and `APP_ENCRYPTION_KEY` are set and cookies are secure. `TRADER_COOKIE_SECURE` defaults to `true` in production. Invalid Fernet keys stop startup.
- Put the app behind a TLS reverse proxy and forward `X-Forwarded-Proto: https`. In production, non-HTTPS API requests return `400 HTTPS_REQUIRED` (except `/api/health`), page requests redirect to HTTPS, and responses include HSTS.
- Set `TRADER_ALLOW_ORIGIN` to the public origin when the frontend runs on a different origin.
- Set `TRADER_DATA_DIR` on persistent storage and back up `trader_platform.db` with its `-wal` file. Keep the same keys across restarts. If keys change, stored broker tokens cannot be decrypted and users must sign in again.
- Rate limits are stored in the database table `rate_limit_buckets`, so all processes share the same counters. Login and registration limits are per client IP.
- Trading work for each user takes a database lease in `execution_locks`. The lease serializes scans, approvals, orders, exits and session changes across processes, then commits before releasing. A stale lease from a crashed process expires after `TRADER_EXECUTION_LOCK_TTL_SECONDS` (default 300).
- The background loop takes a separate `automation:worker` lease. Only one worker process runs a tick at a time. You can still run several API processes. The loop is a single thread per process, not a queue.
- Existing databases created before the audit need this one-time index for extra duplicate protection: `CREATE UNIQUE INDEX IF NOT EXISTS uq_active_order_per_user_symbol ON orders (user_id, symbol) WHERE status IN ('pending', 'submitted', 'partial');`
- SQLite runs in WAL mode with a 30 second busy timeout. For many users, move to PostgreSQL through `TRADER_DATABASE_URL`; there is no migration tool yet.
- `/api/health` reports database status, rate limiter type and automation worker statistics: ticks, errors, busy skips, last tick time and last duration. Worker logs use redaction.
- Keep live order submission disabled. Both `TRADER_LIVE_EXECUTION_ENABLED` and `TRADER_COMPLIANCE_APPROVED` must stay `false`. The web app has no route that calls a broker order method.
