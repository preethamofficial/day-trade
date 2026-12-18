"""Background loop that ticks active paper automation sessions.

Paper trading only. A session still needs explicit typed yes, stays time
limited and is revoked on restart, mode change, expiry, emergency stop or
manual stop. The loop never creates or extends a session.
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

from sqlalchemy import select

from backend.database.db import to_naive_utc
from backend.database.models import TradingSession, User
from backend.execution.engine import TradingEngine
from backend.portfolio.service import get_preference

LOGGER = logging.getLogger("trader_platform.automation")


class AutomationWorker:
    def __init__(self, app):
        self.app = app
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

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

    def _run(self) -> None:
        settings = self.app.state.settings
        interval = float(settings.automation_loop_interval_seconds)
        while not self._stop.wait(interval):
            try:
                self._tick_once()
            except Exception as exc:  # keep the loop alive on any single failure
                LOGGER.warning("Automation loop iteration failed: %s", type(exc).__name__)

    def _tick_once(self) -> None:
        settings = self.app.state.settings
        db = self.app.state.db
        now = to_naive_utc(settings.now())
        with db.session() as session:
            user_ids = list(session.scalars(select(TradingSession.user_id).where(
                TradingSession.status == "active", TradingSession.expires_at > now).distinct()).all())
        for user_id in user_ids:
            if self._stop.is_set():
                return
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
            except Exception as exc:
                LOGGER.warning("Automation tick failed for user %s: %s", user_id, type(exc).__name__)


__all__ = ["AutomationWorker"]
