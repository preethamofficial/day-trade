# Security and Order Safety

## Defaults

- Paper trading is the default in every example config.
- Live order placement is disabled in code.
- No tool asks for API keys or tokens in chat. Secrets come from environment
  variables only (`GROWW_ACCESS_TOKEN`, `SEC_USER_AGENT`).
- `.env.example` has placeholders only. `.gitignore` excludes `.env` and
  local output.

## Three order gates

No order goes through unless all three gates are true:

1. `trader-risk` returns PASS for that exact order.
2. The user types `yes` for that exact order in the chat.
3. The broker side approves (the brokerage connector approval card or the
   broker's own approval).

`trader_core.workflow.Pipeline.order_preparation_allowed()` always returns
`live_order_allowed: False` and keeps `user_confirmed_this_order` and
`broker_approval` false. Passing all stages allows a preview only.

`trader_core.groww.build_order_preview()` returns `sent: False` and all four
gates false (`risk_passed`, `explicit_user_confirmation`,
`broker_side_approval`, `live_execution_enabled`).

## Groww read-only client

- Methods `place_order`, `modify_order` and `cancel_order` always raise
  `GrowwBlockedError`.
- `_request` refuses anything except GET.
- Paths must match the read-only allowlist in `groww.READ_ONLY_PATHS`.
- The token is sent in the `Authorization` header only. It is never logged,
  stored or included in `repr`, status or errors (`redact_secrets` cleans
  messages).
- HTTP 401 or 403 raises `GrowwAuthError` with a reminder that tokens expire
  daily at 06:00 IST. HTTP 429 raises a rate limit error.

## Secrets and redaction

`workspace.redact_secrets` removes values under keys containing token,
secret, password, api_key or authorization, and strips `Bearer` values and
key-value patterns from strings before logs or artifacts are saved.

## Version 3 safeguards

- Hard limits: INR 5,000 max capital, 10 slots, INR 500 per slot including
  charges, 20 percent stop loss, INR 1,000 daily loss limit, kill switch
  below INR 4,000 equity.
- No leverage, no F&O, no short selling, no forced trades.
- `SessionAuthorization` needs an explicit `yes` for one named session date.
  It never auto-renews and never enables live orders.
- `reconcile_executions` counts fills only from broker trade rows. A broker
  order marked executed without trade rows is `UNVERIFIED` with zero filled
  quantity. Unplanned broker orders and trades are listed.
- The daily report flags non-clean reconciliation and never assumes a fill.

## Files and workspace

Artifact paths go through `workspace.safe_path`, which refuses paths outside
the workspace root. JSON writes are atomic so readers never see a partial
file.

## Reporting a problem

If you find a safety bug, do not place live orders. Open a private report to
the repository owner instead of a public issue with account details.
