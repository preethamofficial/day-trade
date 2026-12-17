"""Validated configuration for the extended project.

Defaults match the upstream example config (guide example values, not
recommendations). Paper trading is the safe default: any missing or ambiguous
"paper" value resolves to True, never live.
"""

from __future__ import annotations

import copy
import json
import os
from typing import Any, Dict, List, Optional, Tuple

from .markets import get_profile, parse_hhmm

CONFIG_SCHEMA_VERSION = "1.0"

DEFAULTS: Dict[str, Any] = {
    "schema_version": CONFIG_SCHEMA_VERSION,
    "market": "us",
    "currency": None,
    "budget": None,
    "cash_buffer_pct": 10,
    "max_position_pct": 75,
    "max_order_usd": 4000,
    "min_order_usd": 5,
    "max_loss_per_trade_usd": 50,
    "max_daily_loss_usd": 150,
    "max_trades_per_day": 3,
    "max_orders_per_day": 10,
    "min_reward_risk": 1.0,
    "require_stop": True,
    "no_entries_before": "09:45",
    "no_entries_after": "15:30",
    "flat_by": "15:55",
    "fractional": False,
    "broker": "alpaca",
    "paper": True,
    "blocked": [],
    "allow_options": False,
    "allow_margin": False,
    "allow_short": False,
    "pdt_guard": False,
    "sec_user_agent": "",
    "market_holidays": [],
    "kill_switch": False,
}

_TIME_KEYS = ("no_entries_before", "no_entries_after", "flat_by")


class ConfigError(Exception):
    pass


def default_config() -> Dict[str, Any]:
    return copy.deepcopy(DEFAULTS)


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def migrate_config(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Fill defaults and upgrade older flat configs. Unknown keys are kept."""
    if not isinstance(raw, dict):
        raise ConfigError("config must be a JSON object")
    warnings: List[str] = []
    cfg = default_config()
    cfg.update(raw)
    if "schema_version" not in raw:
        cfg["schema_version"] = CONFIG_SCHEMA_VERSION
    if "market" not in raw:
        cfg["market"] = "us"
    return cfg, warnings


def validate_config(cfg: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Return (clean_config, warnings). Raises ConfigError on unsafe/invalid values."""
    if not isinstance(cfg, dict):
        raise ConfigError("config must be a JSON object")
    clean, warnings = migrate_config(cfg)

    try:
        profile = get_profile(clean.get("market"))
    except ValueError as exc:
        raise ConfigError(str(exc))
    clean["market"] = profile.key
    if not clean.get("currency"):
        clean["currency"] = profile.currency
    elif clean["currency"] != profile.currency:
        raise ConfigError(
            "config currency %r does not match the %s market currency %s"
            % (clean["currency"], profile.key, profile.currency)
        )

    # Paper safety: only the literal false turns paper mode off, and even then
    # live order placement stays disabled elsewhere. Ambiguous values stay paper.
    paper = clean.get("paper", True)
    if paper is True:
        clean["paper"] = True
    elif paper is False:
        clean["paper"] = False
        warnings.append("paper is false in config: this project still blocks live orders by default")
    else:
        clean["paper"] = True
        warnings.append("ambiguous paper value %r resolved to paper mode (True)" % (paper,))

    for key in ("cash_buffer_pct", "max_position_pct"):
        if not _is_number(clean.get(key)):
            raise ConfigError("%s must be a number" % key)
    if not 0 <= float(clean["cash_buffer_pct"]) < 100:
        raise ConfigError("cash_buffer_pct must be between 0 and 100")
    if not 0 < float(clean["max_position_pct"]) <= 100:
        raise ConfigError("max_position_pct must be above 0 and at most 100")

    for key in ("budget", "max_order_usd", "min_order_usd", "max_loss_per_trade_usd",
                "max_daily_loss_usd", "min_reward_risk"):
        val = clean.get(key)
        if val is not None and (not _is_number(val) or float(val) < 0):
            raise ConfigError("%s must be a non-negative number" % key)

    for key in ("max_trades_per_day", "max_orders_per_day"):
        val = clean.get(key)
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            raise ConfigError("%s must be a non-negative integer" % key)

    for key in _TIME_KEYS:
        try:
            parse_hhmm(clean.get(key))
        except ValueError as exc:
            raise ConfigError("%s: %s" % (key, exc))

    for key in ("require_stop", "fractional", "allow_options", "allow_margin",
                "allow_short", "pdt_guard", "kill_switch"):
        if not isinstance(clean.get(key), bool):
            raise ConfigError("%s must be true or false" % key)

    if not isinstance(clean.get("blocked"), list):
        raise ConfigError("blocked must be a list of tickers")
    clean["blocked"] = [str(b).strip().upper() for b in clean["blocked"] if str(b).strip()]

    if "market_holidays" in clean and not isinstance(clean["market_holidays"], list):
        raise ConfigError("market_holidays must be a list of YYYY-MM-DD dates")

    if clean["require_stop"] is False:
        warnings.append("require_stop is false: risk checks will not require a stop")

    return clean, warnings


def load_config(path: Optional[str] = None) -> Tuple[Dict[str, Any], List[str]]:
    """Load, migrate and validate config.

    With no path, or a path that does not exist, returns the validated
    defaults. An explicit existing file that is malformed raises ConfigError.
    """
    if path is None:
        return validate_config(default_config())
    if not os.path.exists(path):
        return validate_config(default_config())
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError("cannot read config %s: %s" % (path, exc))
    return validate_config(raw)


def save_config(path: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    clean, warnings = validate_config(cfg)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(clean, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)
    return clean


def effective_paper(cfg: Optional[Dict[str, Any]]) -> bool:
    """Safe mode: only an explicit boolean False counts as not-paper."""
    if not isinstance(cfg, dict):
        return True
    return cfg.get("paper") is not False
