"""Environment-driven settings. Secrets are read from the environment or a local data file.

Nothing here puts a broker token into source code, logs or browser storage.
Live order submission needs two separate flags and remains off by default.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = ROOT / "data"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


def _read_or_create_secret(path: Path, generator: Callable[[], str]) -> str:
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = generator()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return value


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Settings:
    app_name: str = "Day Trader Platform"
    environment: str = "development"
    data_dir: Path = DEFAULT_DATA_DIR
    database_url: Optional[str] = None
    secret_key: Optional[str] = None
    encryption_key: Optional[str] = None
    frontend_dist: Optional[Path] = None
    session_cookie: str = "trader_session"
    csrf_cookie: str = "trader_csrf"
    oauth_state_cookie: str = "trader_oauth_state"
    session_ttl_hours: int = 12
    cookie_secure: bool = False
    cookie_samesite: str = "lax"
    # Live order submission requires BOTH flags. Both default to false and the
    # compliance review has not passed, so live alerts stay disabled.
    live_execution_enabled: bool = False
    compliance_approved: bool = False
    paper_slippage_bps: int = 5
    max_quote_age_seconds: int = 60
    max_candle_age_minutes: int = 20
    universe_scan_limit: int = 20
    min_turnover_inr: float = 5_00_00_000.0
    allow_origin: Optional[str] = None
    # Broker app settings (never per-user secrets in the database).
    groww_base_url: str = "https://api.groww.in"
    groww_docs_url: str = "https://groww.in/trade-api/docs"
    groww_token_page: str = "https://groww.in/user/profile/trading-apis"
    angel_one_api_key: Optional[str] = None
    angel_one_redirect_uri: Optional[str] = None
    angel_one_static_ip_registered: bool = False
    angel_one_base_url: str = "https://apiconnect.angelone.in"
    angel_one_login_base: str = "https://smartapi.angelone.in/publisher-login"
    angel_one_instrument_master_url: str = (
        "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
    )
    now_fn: Callable[[], datetime] = field(default=_utc_now)
    # Test-only switch: disable rate limit checks.
    rate_limit_enabled: bool = True
    # Background loop that ticks active paper automation sessions automatically.
    automation_loop_enabled: bool = True
    automation_loop_interval_seconds: int = 15
    execution_lock_ttl_seconds: int = 300
    execution_lock_wait_seconds: float = 0.75

    @classmethod
    def from_env(cls, data_dir: Optional[Path] = None, **overrides) -> "Settings":
        data = Path(data_dir) if data_dir else Path(os.environ.get("TRADER_DATA_DIR", str(DEFAULT_DATA_DIR)))
        data.mkdir(parents=True, exist_ok=True)
        env = os.environ
        environment = str(env.get("TRADER_ENV", "development")).strip().lower() or "development"
        is_production = environment in ("production", "prod")
        settings = cls(
            app_name="Day Trader Platform",
            environment=environment,
            data_dir=data,
            database_url=env.get("TRADER_DATABASE_URL"),
            secret_key=env.get("APP_SECRET_KEY"),
            encryption_key=env.get("APP_ENCRYPTION_KEY"),
            frontend_dist=Path(env.get("TRADER_FRONTEND_DIST", str(ROOT / "frontend" / "dist"))),
            # Production defaults to secure cookies. Development keeps the local default.
            cookie_secure=_env_bool("TRADER_COOKIE_SECURE", is_production),
            live_execution_enabled=_env_bool("TRADER_LIVE_EXECUTION_ENABLED", False),
            compliance_approved=_env_bool("TRADER_COMPLIANCE_APPROVED", False),
            paper_slippage_bps=_env_int("TRADER_PAPER_SLIPPAGE_BPS", 5),
            max_quote_age_seconds=_env_int("TRADER_MAX_QUOTE_AGE_SECONDS", 60),
            max_candle_age_minutes=_env_int("TRADER_MAX_CANDLE_AGE_MINUTES", 20),
            universe_scan_limit=_env_int("TRADER_UNIVERSE_SCAN_LIMIT", 20),
            allow_origin=env.get("TRADER_ALLOW_ORIGIN"),
            groww_base_url=env.get("GROWW_API_BASE_URL", "https://api.groww.in"),
            angel_one_api_key=env.get("ANGEL_ONE_API_KEY"),
            angel_one_redirect_uri=env.get(
                "ANGEL_ONE_REDIRECT_URI", "http://127.0.0.1:8000/api/brokers/angel-one/callback"
            ),
            angel_one_static_ip_registered=_env_bool("ANGEL_ONE_STATIC_IP_REGISTERED", False),
            angel_one_base_url=env.get("ANGEL_ONE_API_BASE_URL", "https://apiconnect.angelone.in"),
            rate_limit_enabled=_env_bool("TRADER_RATE_LIMIT_ENABLED", True),
            automation_loop_enabled=_env_bool("TRADER_AUTOMATION_LOOP_ENABLED", True),
            automation_loop_interval_seconds=max(5, _env_int("TRADER_AUTOMATION_LOOP_INTERVAL_SECONDS", 15)),
            execution_lock_ttl_seconds=max(30, _env_int("TRADER_EXECUTION_LOCK_TTL_SECONDS", 300)),
            execution_lock_wait_seconds=max(0.0, _env_float("TRADER_EXECUTION_LOCK_WAIT_SECONDS", 0.75)),
        )
        for key, value in overrides.items():
            setattr(settings, key, value)
        settings.validate_production()
        settings.ensure_keys()
        return settings

    @property
    def is_production(self) -> bool:
        return str(self.environment or "").strip().lower() in ("production", "prod")

    def validate_production(self) -> None:
        """Fail fast when production settings are unsafe."""
        if not self.is_production:
            return
        problems = []
        if not self.secret_key:
            problems.append("APP_SECRET_KEY is required")
        if not self.encryption_key:
            problems.append("APP_ENCRYPTION_KEY is required")
        if not self.cookie_secure:
            problems.append("TRADER_COOKIE_SECURE must be true")
        if self.cookie_samesite not in ("lax", "strict"):
            problems.append("cookie samesite must be lax or strict")
        if problems:
            raise RuntimeError("Unsafe production configuration: " + "; ".join(problems) + ".")
        if self.encryption_key:
            try:
                from cryptography.fernet import Fernet
                Fernet(self.encryption_key.encode("ascii"))
            except Exception:
                raise RuntimeError("APP_ENCRYPTION_KEY is not a valid Fernet key.")

    def ensure_keys(self) -> None:
        if not self.secret_key:
            self.secret_key = _read_or_create_secret(
                self.data_dir / ".app_secret", lambda: os.urandom(32).hex()
            )
        if not self.encryption_key:
            self.encryption_key = _read_or_create_secret(
                self.data_dir / ".encryption_key", _new_fernet_key
            )
        if self.frontend_dist is None:
            self.frontend_dist = ROOT / "frontend" / "dist"

    @property
    def effective_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return "sqlite:///" + str((self.data_dir / "trader_platform.db").resolve()).replace("\\", "/")

    @property
    def live_orders_allowed(self) -> bool:
        """Both an explicit deployment flag and compliance approval are needed."""
        return bool(self.live_execution_enabled and self.compliance_approved)

    def now(self) -> datetime:
        value = self.now_fn()
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def _new_fernet_key() -> str:
    import base64

    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


_CACHED: Optional[Settings] = None


def get_settings() -> Settings:
    global _CACHED
    if _CACHED is None:
        _CACHED = Settings.from_env()
    return _CACHED


def reset_settings_cache() -> None:
    global _CACHED
    _CACHED = None
