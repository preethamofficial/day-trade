"""Small in-process sliding-window rate limiter."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple

from backend.errors import RateLimitError


class RateLimiter:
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
