"""Background loop that ticks active paper automation sessions.

Paper trading only. A session still needs explicit typed yes, stays time
limited and is revoked on restart, mode change, expiry, emergency stop or
manual stop. The loop never creates or extends a session.

Only one worker process at a time may run a tick. Each tick first takes a
database lease (automation:worker). A second process sees the lease and skips.
Inside the tick, each user's trading work also takes the per-user database
execution lock, so two processes can never place duplicate orders for a user.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy import select

from backend.auth.security import safe_error_message
from backend.database.db import iso_utc, to_naive_utc
from backend.database.locks import acquire_db_lock, release_db_lock
from backend.database.models import TradingSession, User
from backend.errors import EngineError
from backend.execution.engine import TradingEngine
from backend.portfolio.service import get_preference

LOGGER = logging.getLogger("trader_platform.automation")
WORKER_LOCK_NAME = "automation:worker"


class AutomationWorker:
    def __init__(self, app):
        self.app = app
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._stats_lock = threading.Lock()
        self._ticks = 0
        self._errors = 0
        self._busy_skips = 0
        self._last_tick_at: Optional[datetime] = None
        self._last_error: Optional[str] = None
        self._last_duration_ms: Optional[int] = None

    def start(self) -> None:
        settings = self.app.state.settings
        if not settings.automation_loop_enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="paper-automation-loop", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def snapshot(self) -> Dict[str, Any]:
        settings = self.app.state.settings
        with self._stats_lock:
            return {
                "enabled": bool(settings.automation_loop_enabled),
                "running": self.running(),
                "interval_seconds": settings.automation_loop_interval_seconds,
                "ticks": self._ticks,
                "errors": self._errors,
                "busy_skips": self._busy_skips,
                "last_tick_at": iso_utc(to_naive_utc(self._last_tick_at)) if self._last_tick_at else None,
                "last_error": self._last_error,
                "last_duration_ms": self._last_duration_ms,
            }

    def _record(self, *, tick: bool = False, error: Optional[str] = None,
                busy: bool = False, duration_ms: Optional[int] = None) -> None:
        with self._stats_lock:
            if tick:
                self._ticks += 1
                self._last_tick_at = self.app.state.settings.now()
                self._last_duration_ms = duration_ms
            if error is not None:
                self._errors += 1
                self._last_error = error[:240]
            if busy:
                self._busy_skips += 1

    def _run(self) -> None:
        settings = self.app.state.settings
        interval = float(settings.automation_loop_interval_seconds)
        while not self._stop.wait(interval):
            try:
                self._tick_once()
            except Exception as exc:  # keep the loop alive on any single failure
                message = safe_error_message(exc)
                self._record(error=type(exc).__name__ + ": " + message)
                LOGGER.warning("Automation loop iteration failed: %s", message)

    def _tick_once(self) -> Dict[str, Any]:
        settings = self.app.state.settings
        db = self.app.state.db
        owner = uuid.uuid4().hex
        lease_ttl = max(120, int(settings.automation_loop_interval_seconds) * 4)
        if not acquire_db_lock(db.engine, WORKER_LOCK_NAME, owner, lease_ttl, settings.now(), wait_seconds=0.0):
            self._record(busy=True)
            return {"status": "worker_lease_busy"}
        started = time.monotonic()
        result: Dict[str, Any] = {"status": "ok", "users": 0, "busy_users": 0}
        try:
            now = to_naive_utc(settings.now())
            with db.session() as session:
                user_ids = list(session.scalars(select(TradingSession.user_id).where(
                    TradingSession.status == "active", TradingSession.expires_at > now).distinct()).all())
            for user_id in user_ids:
                if self._stop.is_set():
                    break
                try:
                    with db.session() as session:
                        user = session.get(User, user_id)
                        if user is None or not user.is_active:
                            continue
                        pref = get_preference(session, user_id)
                        if pref.mode != "automation" or pref.engine_paused or pref.emergency_stop:
                            continue
                        engine = TradingEngine(session, user, settings,
                                               market_factory=self.app.state.market_factory)
                        engine.automation_tick()
                        result["users"] += 1
                except EngineError as exc:
                    if exc.code == "ENGINE_BUSY":
                        result["busy_users"] += 1
                        self._record(busy=True)
                        continue
                    message = safe_error_message(exc)
                    self._record(error=message)
                    LOGGER.warning("Automation tick failed for user %s: %s", user_id, message)
                except Exception as exc:
                    message = safe_error_message(exc)
                    self._record(error=type(exc).__name__ + ": " + message)
                    LOGGER.warning("Automation tick failed for user %s: %s", user_id, message)
        except Exception as exc:
            message = safe_error_message(exc)
            self._record(error=type(exc).__name__ + ": " + message)
            LOGGER.warning("Automation worker tick failed: %s", message)
        finally:
            release_db_lock(db.engine, WORKER_LOCK_NAME, owner)
        duration_ms = int((time.monotonic() - started) * 1000)
        self._record(tick=True, duration_ms=duration_ms)
        result["duration_ms"] = duration_ms
        if result["users"] or result["busy_users"]:
            LOGGER.info("Automation tick: users=%d busy=%d duration_ms=%d",
                        result["users"], result["busy_users"], duration_ms)
        return result


__all__ = ["AutomationWorker", "WORKER_LOCK_NAME"]
