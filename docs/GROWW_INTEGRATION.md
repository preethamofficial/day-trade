# Groww integration

Verified against the official Groww Trade API docs on 2026-12-17.

## Authentication
- User generates an access token on the Groww Trading APIs page.
- Token expires daily at 06:00 IST.
- Requests use Authorization: Bearer {token} and X-API-VERSION: 1.0.

## Read endpoints used
- Profile, holdings, positions, margins, orders, trades.
- Live quote and historical candles.

## Order endpoint
- POST /v1/order/create is implemented in the adapter for a future approved live mode.
- It is blocked unless allow_live_orders and live_orders_allowed are both true.
- The platform keeps live order submission disabled.

## Notes
- Groww does not document a token revoke endpoint. Disconnect deletes the local token.
- The user revokes the token on the Groww portal if needed.
