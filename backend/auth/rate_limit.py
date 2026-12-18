"""Database-backed rate limiter shared by all server processes.

Each request increments a counter for (key, identity, fixed window start) in
one atomic upsert. Extra worker processes see the same counters, so limits hold
when more than one server process runs.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.errors import RateLimitError

_UPSERT_SQL = text(
    "INSERT INTO rate_limit_buckets (bucket_key, identity, window_start, count) "
    "VALUES (:key, :identity, :window, 1) "
    "ON CONFLICT (bucket_key, identity, window_start) "
    "DO UPDATE SET count = rate_limit_buckets.count + 1"
)
_SELECT_SQL = text(
    "SELECT count FROM rate_limit_buckets "
    "WHERE bucket_key = :key AND identity = :identity AND window_start = :window"
)
_CLEANUP_SQL = text("DELETE FROM rate_limit_buckets WHERE window_start < :cutoff")


class RateLimiter:
    """Compatibility wrapper for callers that still build an in-memory limiter."""

    def __init__(self, enabled: bool = True, clock=time.monotonic):
        self.enabled = enabled
        self.clock = clock
        self._events: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, identity: str, limit: int, window_seconds: int) -> None:
        if not self.enabled:
            return
        now = self.clock()
        full_key = (key, identity)
        with self._lock:
            q = self._events[full_key]
            cutoff = now - window_seconds
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                raise RateLimitError("Too many requests. Try again in a few moments.")
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


class DatabaseRateLimiter:
    """Shared fixed-window limiter stored in the platform database."""

    def __init__(self, engine, enabled: bool = True, clock=time.time, clock_lock=threading.Lock()):
        self.engine = engine
        self.enabled = enabled
        self.clock = clock
        self._last_cleanup = 0.0
        self._cleanup_lock = clock_lock

    def check(self, key: str, identity: str, limit: int, window_seconds: int) -> None:
        if not self.enabled:
            return
        now = float(self.clock())
        window = int(window_seconds)
        window_start = int(now // window) * window
        bucket_key = str(key)[:64]
        ident = str(identity or "unknown")[:128]
        try:
            with self.engine.begin() as conn:
                conn.execute(_UPSERT_SQL, {"key": bucket_key, "identity": ident, "window": window_start})
                row = conn.execute(_SELECT_SQL, {
                    "key": bucket_key, "identity": ident, "window": window_start,
                }).first()
                count = int(row[0]) if row is not None else 1
                if now - self._last_cleanup > 300:
                    conn.execute(_CLEANUP_SQL, {"cutoff": int(now) - 3600})
                    self._last_cleanup = now
        except OperationalError:
            # Fail closed: do not let a database error silently disable limits.
            raise RateLimitError("Too many requests. Try again in a few moments.")
        if count > int(limit):
            raise RateLimitError("Too many requests. Try again in a few moments.")

    def reset(self) -> None:
        try:
            with self.engine.begin() as conn:
                conn.execute(text("DELETE FROM rate_limit_buckets"))
        except OperationalError:
            pass


__all__ = ["RateLimiter", "DatabaseRateLimiter"]
