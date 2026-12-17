---
name: trader-groww
description: >-
  Groww Account Connector (read-only) and Order Preview. Connects to the user's
  own Groww Trading API with a locally stored access token to read profile,
  holdings, positions, margins, orders, trades, quotes and historical candles.
  Builds a Stage 2 order preview payload and validates it against the documented
  schema, shows the worst-case planned loss and all three order gates, and never
  sends the order. Live order placement is disabled by design and requires a
  separate compliance review and explicit user authorization. Use when the user
  says "connect Groww", "show my Groww holdings", "Groww positions", "preview
  a Groww order", or "check Groww quotes".
argument-hint: "[status | profile | holdings | positions | margins | orders | quote | preview]"
---

# trader-groww

This skill connects to the user's Groww account in read-only mode and prepares
order previews for human review. It is not a paper account: a small real Groww
balance is still real money. Never send live orders from this skill.

`${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
export GROWW_ACCESS_TOKEN="your token entered locally, never in chat"
python3 "${CLAUDE_SKILL_DIR}/groww_cli.py" status
python3 "${CLAUDE_SKILL_DIR}/groww_cli.py" profile
python3 "${CLAUDE_SKILL_DIR}/groww_cli.py" holdings
python3 "${CLAUDE_SKILL_DIR}/groww_cli.py" positions
python3 "${CLAUDE_SKILL_DIR}/groww_cli.py" margins
python3 "${CLAUDE_SKILL_DIR}/groww_cli.py" orders --segment CASH
python3 "${CLAUDE_SKILL_DIR}/groww_cli.py" quote --exchange NSE --segment CASH --symbol RELIANCE
python3 "${CLAUDE_SKILL_DIR}/groww_cli.py" preview --symbol RELIANCE --exchange NSE \
  --segment CASH --product MIS --order-type LIMIT --transaction-type BUY \
  --quantity 1 --price 2500 --stop 2450
```

## Connection stages

- **Stage 1: read-only.** Only GET requests on an allowlist are permitted.
  Tokens come from the `GROWW_ACCESS_TOKEN` environment variable. Access tokens
  expire daily at 06:00 IST. Never paste a token, API key or OTP into chat. To
  revoke access, delete the token in Groww and remove the local variable.
- **Stage 2: order preview, no execution.** The preview validates symbol,
  exchange, segment, product, side, quantity, order type, price, validity and
  order reference id. It shows the payload, planned stop, worst-case planned
  loss and the three gates. Nothing is sent.
- **Stage 3: live execution is disabled.** It is not implemented here. It
  requires the compliance checklist in `docs/INDIA_ALGO_COMPLIANCE_CHECK.md`,
  a separate default-off configuration flag, static IP whitelisting with the
  broker and an order-specific confirmation for every order.

## What it reads and writes

| input | what |
| --- | --- |
| `GROWW_ACCESS_TOKEN` | local environment variable only, never saved |
| Groww API | read-only endpoints listed in `docs/DEPENDENCY_AND_DATA_SOURCE_AUDIT.md` |
| stdout | status, account data or order preview |

It never writes credentials, never logs tokens and never calls order create,
modify or cancel. See `docs/SECURITY_AND_ORDER_SAFETY.md`.

## Order gates

1. `trader-risk` returns PASS for that exact proposed order.
2. The user types `yes` for that one order after seeing the preview.
3. The broker side gives a separate one-time approval.

All three are required. There is no blanket approval. A change to symbol,
side, quantity, price or order type invalidates earlier approval.

## Safety

- Not financial advice. Trading can lose real money.
- Paper simulation is the default environment. Groww is not a paper account.
- Never ask the user to paste API keys, tokens or OTPs into chat.
- SEBI retail algo rules apply to automated orders in India. Do not enable
  live automation without the compliance review and the broker's approval.
- An order submission response is not a fill. Track status and trades by
  order reference id and never retry blindly after a timeout.
