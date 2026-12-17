# Security

- Authentication uses an HTTP-only session cookie and a CSRF token.
- Tokens are encrypted at rest with a server key.
- Broker tokens are never returned in API responses, logs or browser storage.
- Official broker APIs only. No passwords, PIN or TOTP are requested.
- Rate limits and Origin checks are enforced.
- Security headers are set by the backend.
- Live order submission stays disabled.
