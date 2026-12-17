# Broker connections

Only official broker APIs are used. The platform never asks for a broker
password, PIN or TOTP. Tokens are encrypted at rest and are never returned
to the browser.

## Groww
- Manual daily access token generated on the Groww Trading APIs page.
- Token expires daily at 06:00 IST.
- Used for read-only profile, holdings, positions, margins, orders, trades,
  quotes and historical candles.

## Angel One
- Official publisher login redirect. The user signs in on the Angel One page.
- Server-level ANGEL_ONE_API_KEY is required.
- Since 1 April 2026, API orders require a registered static IP.
- Used for read-only profile, holdings, positions, margins, orders, trades,
  quotes, candles and instrument master.

## Live orders
Live order submission stays disabled. All orders on this platform are paper
orders filled by the local simulator.
