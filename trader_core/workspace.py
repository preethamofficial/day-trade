"""Shared workspace artifacts: envelopes, atomic writes, validation, redaction.

Every new artifact uses one envelope so downstream skills can check schema
version, symbol, market, time and source before trusting it. Missing, stale,
malformed or incompatible artifacts raise ArtifactError with a machine code
(DATA_UNAVAILABLE, DATA_STALE, ARTIFACT_INVALID, ARTIFACT_INCOMPATIBLE).
"""

from __future__ import annotations

import json
import os
import re
import secrets as _secrets
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Optional

from . import SCHEMA_VERSION

WORKSPACE_DIRS = (
    "state", "scans", "news", "plans", "backtests", "alerts",
    "orders", "logs", "reports",
)

REQUIRED_ENVELOPE_FIELDS = (
    "schema_version", "artifact_type", "run_id", "symbol", "market",
    "generated_at", "timezone", "data_source", "provenance", "payload",
)

_SECRET_KEY_RE = re.compile(r"(token|secret|password|passwd|api[_-]?key|authorization)", re.I)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.I)
_KV_RE = re.compile(
    r'("?(?:api[_-]?key|api[_-]?secret|access[_-]?token|refresh[_-]?token|secret|token|password)"?\s*[:=]\s*"?)([^"\s,}]+)',
    re.I,
)


class ArtifactError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_utc(dt: Optional[datetime] = None) -> str:
    dt = dt or utc_now()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso_utc(text: str) -> datetime:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("timestamp must be text")
    dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def new_run_id(prefix: str = "run") -> str:
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    return "%s-%s-%s" % (prefix, stamp, _secrets.token_hex(3))


def stable_id(*parts: Any) -> str:
    """Deterministic short id to link artifacts in the workflow chain."""
    import hashlib
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def init_workspace(root: str = "trader") -> Dict[str, str]:
    os.makedirs(root, exist_ok=True)
    made = {"root": root}
    for name in WORKSPACE_DIRS:
        path = os.path.join(root, name)
        os.makedirs(path, exist_ok=True)
        made[name] = path
    return made


def safe_path(root: str, relative: str) -> str:
    """Resolve a relative artifact path and refuse anything outside root."""
    if not relative or os.path.isabs(relative):
        raise ArtifactError("ARTIFACT_INVALID", "path must be relative to the workspace")
    root_abs = os.path.abspath(root)
    target = os.path.abspath(os.path.join(root_abs, relative))
    if target != root_abs and not target.startswith(root_abs + os.sep):
        raise ArtifactError("ARTIFACT_INVALID", "path escapes the workspace: %s" % relative)
    return target


def build_envelope(artifact_type: str, symbol: str, market: str, source: str,
                   payload: Dict[str, Any], run_id: Optional[str] = None,
                   data_as_of: Optional[str] = None, timezone_name: str = "UTC",
                   warnings: Optional[Iterable[str]] = None,
                   links: Optional[Dict[str, str]] = None,
                   generated_at: Optional[datetime] = None) -> Dict[str, Any]:
    if not artifact_type:
        raise ArtifactError("ARTIFACT_INVALID", "artifact_type is required")
    if not isinstance(payload, dict):
        raise ArtifactError("ARTIFACT_INVALID", "payload must be an object")
    gen = iso_utc(generated_at)
    rid = run_id or new_run_id(artifact_type)
    doc = {
        "schema_version": SCHEMA_VERSION,
        "artifact_type": artifact_type,
        "artifact_id": stable_id(artifact_type, symbol, rid, gen),
        "run_id": rid,
        "symbol": (symbol or "").upper(),
        "market": (market or "us").lower(),
        "generated_at": gen,
        "timezone": timezone_name,
        "data_source": {"provider": source or "unknown", "data_as_of": data_as_of},
        "provenance": {
            "provider": source or "unknown",
            "data_as_of": data_as_of,
            "retrieval_time": gen,
            "currency": None,
            "adjustment": None,
            "completeness": "unknown",
            "provider_warning": None,
        },
        "links": dict(links or {}),
        "warnings": list(warnings or []),
        "payload": payload,
    }
    return doc


def atomic_write_json(path: str, doc: Dict[str, Any]) -> None:
    """Write JSON so a reader never sees a half-written file."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    if not isinstance(doc, dict):
        raise ArtifactError("ARTIFACT_INVALID", "artifact must be a JSON object")
    try:
        text = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    except (TypeError, ValueError) as exc:
        raise ArtifactError("ARTIFACT_INVALID", "artifact is not serializable: %s" % exc)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def validate_envelope(doc: Any, expected_type: Optional[str] = None) -> Dict[str, Any]:
    if not isinstance(doc, dict):
        raise ArtifactError("ARTIFACT_INVALID", "artifact is not a JSON object")
    for field in REQUIRED_ENVELOPE_FIELDS:
        if field not in doc:
            raise ArtifactError("ARTIFACT_INVALID", "artifact is missing %s" % field)
    if str(doc.get("schema_version")) != SCHEMA_VERSION:
        raise ArtifactError(
            "ARTIFACT_INCOMPATIBLE",
            "schema_version %r is not supported (need %s)" % (doc.get("schema_version"), SCHEMA_VERSION),
        )
    if expected_type and doc.get("artifact_type") != expected_type:
        raise ArtifactError(
            "ARTIFACT_INCOMPATIBLE",
            "artifact_type %r is not %r" % (doc.get("artifact_type"), expected_type),
        )
    if not isinstance(doc.get("payload"), dict):
        raise ArtifactError("ARTIFACT_INVALID", "payload is not an object")
    try:
        parse_iso_utc(doc["generated_at"])
    except (ValueError, TypeError):
        raise ArtifactError("ARTIFACT_INVALID", "generated_at is not an ISO timestamp")
    return doc


def read_artifact(path: str, expected_type: Optional[str] = None,
                  max_age_seconds: Optional[int] = None,
                  now: Optional[datetime] = None,
                  allowed_symbol: Optional[str] = None) -> Dict[str, Any]:
    """Read and validate an artifact. Never returns stale or malformed data."""
    if not os.path.exists(path):
        raise ArtifactError("DATA_UNAVAILABLE", "no artifact at %s" % path)
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise ArtifactError("ARTIFACT_INVALID", "cannot read %s: %s" % (path, exc))
    validate_envelope(doc, expected_type)
    if allowed_symbol is not None and doc.get("symbol") != allowed_symbol.upper():
        raise ArtifactError(
            "ARTIFACT_INCOMPATIBLE",
            "artifact is for %s, not %s" % (doc.get("symbol"), allowed_symbol.upper()),
        )
    if max_age_seconds is not None:
        generated = parse_iso_utc(doc["generated_at"])
        current = now or utc_now()
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        age = (current - generated).total_seconds()
        if age > max_age_seconds:
            raise ArtifactError(
                "DATA_STALE",
                "artifact is %d seconds old (limit %d seconds): %s" % (int(age), max_age_seconds, path),
            )
    return doc


def redact_secrets(value: Any) -> Any:
    """Remove credentials from text, dicts and lists before logging or saving."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if _SECRET_KEY_RE.search(str(k)) and not isinstance(v, (dict, list)):
                out[k] = "***REDACTED***"
            else:
                out[k] = redact_secrets(v)
        return out
    if isinstance(value, list):
        return [redact_secrets(v) for v in value]
    if isinstance(value, str):
        text = _BEARER_RE.sub(r"\1***REDACTED***", value)
        text = _KV_RE.sub(r"\1***REDACTED***", text)
        return text
    return value
