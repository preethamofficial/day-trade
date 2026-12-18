"""Password hashing, signed login tokens, token encryption and redaction."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from trader_core.workspace import redact_secrets

from backend.errors import AppError

JWT_ALG = "HS256"
_ISSUER = "day-trader-platform"


def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 10:
        raise AppError("Password must be at least 10 characters.", "WEAK_PASSWORD", 422)
    if len(password) > 256:
        raise AppError("Password is too long.", "PASSWORD_TOO_LONG", 422)
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    if not password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except (ValueError, TypeError):
        return False


def _jwt_key(secret_key: str) -> bytes:
    # Derive a fixed-length key from the app secret.
    return hashlib.sha256(str(secret_key).encode("utf-8")).digest()


def create_access_token(user_id: int, jti: str, secret_key: str, expires_at: datetime,
                        now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    payload = {
        "sub": str(user_id),
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "iss": _ISSUER,
    }
    return jwt.encode(payload, _jwt_key(secret_key), algorithm=JWT_ALG)


def decode_access_token(token: str, secret_key: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    try:
        if now is not None:
            payload = jwt.decode(token, _jwt_key(secret_key), algorithms=[JWT_ALG],
                                 issuer=_ISSUER, options={"verify_exp": False})
            exp = payload.get("exp")
            if exp is None or int(exp) <= int(now.timestamp()):
                raise AppError("Session expired. Sign in again.", "SESSION_EXPIRED", 401)
            return payload
        return jwt.decode(token, _jwt_key(secret_key), algorithms=[JWT_ALG], issuer=_ISSUER)
    except jwt.ExpiredSignatureError:
        raise AppError("Session expired. Sign in again.", "SESSION_EXPIRED", 401)
    except jwt.InvalidTokenError:
        raise AppError("Invalid session. Sign in again.", "SESSION_INVALID", 401)


class TokenCipher:
    """Encrypt broker tokens at rest with Fernet."""

    def __init__(self, fernet_key: str):
        try:
            self._fernet = Fernet(fernet_key.encode("ascii"))
        except Exception:
            raise AppError("APP_ENCRYPTION_KEY is not a valid Fernet key.", "ENCRYPTION_KEY_INVALID", 500)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken:
            raise AppError("Stored broker token cannot be decrypted. Reconnect the broker.",
                           "TOKEN_UNREADABLE", 409)

    def encrypt_json(self, data: Dict[str, Any]) -> str:
        return self.encrypt(json.dumps(data, separators=(",", ":")))

    def decrypt_json(self, ciphertext: str) -> Dict[str, Any]:
        try:
            value = json.loads(self.decrypt(ciphertext))
        except (ValueError, TypeError):
            raise AppError("Stored broker token is invalid. Reconnect the broker.", "TOKEN_UNREADABLE", 409)
        if not isinstance(value, dict):
            raise AppError("Stored broker token is invalid. Reconnect the broker.", "TOKEN_UNREADABLE", 409)
        return value


def new_jti() -> str:
    return secrets.token_urlsafe(24)


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def new_state_token() -> str:
    return secrets.token_urlsafe(24)


def safe_error_message(exc: Exception) -> str:
    """Redact possible secrets from an error message before it is stored or returned."""
    text = redact_secrets(str(exc))
    return str(text)[:400]


class SecretRedactionFilter(logging.Filter):
    """Logging filter that strips bearer tokens and secret-like key values."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact_secrets(str(record.getMessage()))
            record.args = ()
        except Exception:
            record.msg = "log redaction failed"
            record.args = ()
        return True


def install_log_redaction() -> None:
    """Attach the redaction filter to the root logger, uvicorn loggers and every handler.

    Uvicorn access logs include the request path and query string. The Angel One
    callback carries tokens in the query string, so those loggers must be covered
    too, not only the root handler.
    """
    loggers = [logging.getLogger()]
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "fastapi"):
        loggers.append(logging.getLogger(name))
    for logger in list(logging.root.manager.loggerDict.values()):
        if isinstance(logger, logging.Logger):
            loggers.append(logger)
    seen = set()
    for logger in loggers:
        if id(logger) in seen:
            continue
        seen.add(id(logger))
        if not any(isinstance(f, SecretRedactionFilter) for f in logger.filters):
            logger.addFilter(SecretRedactionFilter())
        for handler in logger.handlers:
            if not any(isinstance(f, SecretRedactionFilter) for f in handler.filters):
                handler.addFilter(SecretRedactionFilter())
