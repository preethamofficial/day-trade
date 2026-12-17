"""Application error types with safe, structured API responses."""

from __future__ import annotations

from typing import Any, Dict, Optional


class AppError(Exception):
    def __init__(self, message: str, code: str = "APP_ERROR", status_code: int = 400,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


class AuthError(AppError):
    def __init__(self, message: str = "Authentication required", code: str = "AUTH_REQUIRED"):
        super().__init__(message, code, 401)


class ForbiddenError(AppError):
    def __init__(self, message: str, code: str = "FORBIDDEN"):
        super().__init__(message, code, 403)


class NotFoundError(AppError):
    def __init__(self, message: str, code: str = "NOT_FOUND"):
        super().__init__(message, code, 404)


class ConflictError(AppError):
    def __init__(self, message: str, code: str = "CONFLICT", details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code, 409, details)


class RateLimitError(AppError):
    def __init__(self, message: str = "Too many requests. Wait and try again."):
        super().__init__(message, "RATE_LIMITED", 429)


class BrokerError(Exception):
    def __init__(self, message: str, code: str = "BROKER_ERROR", status_code: Optional[int] = None,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}

    def as_app_error(self) -> AppError:
        status = 502
        if self.code in ("BROKER_AUTH", "BROKER_TOKEN_EXPIRED", "BROKER_AUTH_REQUIRED"):
            status = 401
        elif self.code in ("BROKER_RATE_LIMIT",):
            status = 429
        elif self.code in ("BROKER_BLOCKED", "LIVE_EXECUTION_DISABLED", "STATIC_IP_NOT_REGISTERED",
                           "BROKER_API_UNAVAILABLE"):
            status = 409
        elif self.code in ("BROKER_NOT_CONNECTED", "BROKER_NOT_CONFIGURED"):
            status = 409
        elif self.code in ("BROKER_INVALID_RESPONSE", "DATA_INVALID"):
            status = 502
        return AppError(self.message, self.code, status, self.details)


class EngineError(AppError):
    def __init__(self, message: str, code: str = "ENGINE_ERROR", status_code: int = 409,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message, code, status_code, details)
