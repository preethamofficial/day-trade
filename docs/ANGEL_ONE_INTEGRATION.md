# Angel One integration

Verified against the official Angel One SmartAPI docs on 2026-12-17.

## Authentication
- Publisher login redirect returns auth_token and feed_token to the redirect URL.
- The app never asks for or stores the client PIN, password or TOTP.
- Server-level ANGEL_ONE_API_KEY is required.

## Headers
All post methods use X-PrivateKey, X-UserType, X-SourceID, Authorization,
X-ClientLocalIP, X-ClientPublicIP and X-MACAddress.

## Read endpoints used
- Profile, holdings, positions, margins, orders, trades.
- LTP, historical candles and instrument master.

## Static IP rule
Since 1 April 2026, Angel One accepts API orders only from a registered
static IP. The platform records whether registration is confirmed and blocks
order submission until it is confirmed.

## Live orders
Live order submission stays disabled pending compliance review.
