"""Trading engine: scan, propose, authorize, execute paper orders, monitor and stop.

Safety model:
  - Mode A analysis only: never creates an order.
  - Mode B approval required: a human approves each proposal; backend risk runs again.
  - Mode C bounded automation: needs an explicit, broker-specific, time-limited,
    revocable session. Sessions expire automatically. App restart disarms all.
  - Emergency stop blocks every new order submission until the user resets it.
  - Live order submission is disabled. Paper fills are simulated.
"""

from __future__ import annotations

import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from trader_core import charges as charges_core
from trader_core.india_v3 import DAILY_LOSS_LIMIT_INR, MAX_CAPITAL_INR, allocate_slot
from trader_core.markets import get_profile, parse_hhmm, round_to_tick

from backend.audit import service as audit_service
from backend.brokers import registry
from backend.brokers.base import clean_symbol, parse_timestamp
from backend.brokers.service import effective_status, get_connection
from backend.config.settings import Settings
from backend.database.db import iso_utc, to_naive_utc
from backend.database.locks import acquire_db_lock, release_db_lock
from backend.database.models import (
    AiAnalysis, Execution, Order, OrderProposal, Position, TradingPreference, TradingSession, User,
)
from backend.errors import AppError, BrokerError, ConflictError, EngineError, NotFoundError
from backend.execution import paper
from backend.market_data.service import get_market_provider
from backend.market_data.universe import lookup, universe
from backend.portfolio import service as portfolio
from backend.portfolio.service import (
    account_state, create_snapshot, get_or_create_account, get_preference, open_positions,
    serialize_analysis, serialize_order, serialize_position, serialize_proposal,
)
from backend.risk import service as risk
from backend.risk.service import build_plan, preference_config, validate_exit, validate_new_entry
from backend.stock_discovery.engine import discover_opportunities

IST = ZoneInfo("Asia/Kolkata")
PROFILE = get_profile("india")
TICK = PROFILE.tick_size

_LOCKS: Dict[int, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(user_id: int) -> threading.RLock:
    with _LOCKS_GUARD:
        if user_id not in _LOCKS:
            _LOCKS[user_id] = threading.RLock()
        return _LOCKS[user_id]


def _minutes(hhmm: str) -> int:
    hh, mm = parse_hhmm(hhmm)
    return hh * 60 + mm


def serialize_session(s: TradingSession, now: Optional[datetime] = None) -> Dict[str, Any]:
    ref = to_naive_utc(now) if now is not None else datetime.now(timezone.utc).replace(tzinfo=None)
    status = s.status
    expires = s.expires_at
    if status == "active" and expires is not None and expires <= ref:
        status = "expired"
    return {
        "id": s.id,
        "broker": s.broker,
        "mode": s.mode,
        "paper": bool(s.paper),
        "status": status,
        "authorized_by": s.authorized_by,
        "authorized_at": iso_utc(s.authorized_at),
        "expires_at": iso_utc(s.expires_at),
        "stopped_at": iso_utc(s.stopped_at),
        "stop_reason": s.stop_reason,
        "live_execution_enabled": False,
        "limits": s.limits_json or {},
        "created_at": iso_utc(s.created_at),
    }


def disarm_all_sessions(db: Session, settings: Settings, reason: str = "APP_RESTART") -> int:
    """Revoke every active session. Called on application start so a restart never resumes automation."""
    rows = db.scalars(select(TradingSession).where(TradingSession.status == "active")).all()
    now = to_naive_utc(settings.now())
    for row in rows:
        row.status = "revoked" if reason != "APP_RESTART" else "revoked"
        row.stopped_at = now
        row.stop_reason = reason
        audit_service.audit(db, row.user_id, "session.disarmed", "trading_session", str(row.id),
                            {"reason": reason})
        audit_service.activity(db, row.user_id, "session_disarmed",
                               "Trading session disarmed on application start. Authorize a new session to automate.",
                               "warning", {"session_id": row.id, "reason": reason})
    return len(rows)


class TradingEngine:
    def __init__(self, db: Session, user: User, settings: Settings, market_factory=None):
        self.db = db
        self.user = user
        self.settings = settings
        self.market_factory = market_factory
        self._lock_depth = 0
        self._lock_owner: Optional[str] = None

    @contextmanager
    def _execution_lock(self):
        """Serialize trading work for this user across threads and processes.

        The in-process lock removes local contention. The database lease makes
        the lock hold across server processes. The transaction is committed
        before the lease is released, so the next owner sees all new rows.
        Nested calls inside one engine instance reuse the outer lease.
        """
        if self._lock_depth > 0:
            self._lock_depth += 1
            try:
                yield
            finally:
                self._lock_depth -= 1
            return
        # Commit any pending read or setup write first. This releases a SQLite
        # write transaction so the lock table write on another connection cannot block.
        self.db.commit()
        local_lock = _lock_for(self.user.id)
        local_lock.acquire()
        owner = uuid.uuid4().hex
        name = "engine:user:%d" % int(self.user.id)
        acquired = acquire_db_lock(
            self.db.get_bind(), name, owner, self.settings.execution_lock_ttl_seconds,
            self.settings.now(), wait_seconds=self.settings.execution_lock_wait_seconds,
        )
        if not acquired:
            local_lock.release()
            raise EngineError(
                "Another trading operation is in progress for this account. Try again.",
                "ENGINE_BUSY", 409, {"reasons": ["ENGINE_BUSY"]},
            )
        self._lock_owner = owner
        self._lock_depth = 1
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        finally:
            self._lock_depth = 0
            try:
                release_db_lock(self.db.get_bind(), name, owner)
            except Exception:
                pass
            finally:
                self._lock_owner = None
                local_lock.release()

    # ------------------------------------------------------------------ helpers

    def _now(self) -> datetime:
        return self.settings.now()

    def _naive_now(self) -> datetime:
        return to_naive_utc(self._now())

    def _provider(self, pref: Optional[TradingPreference] = None):
        pref = pref or get_preference(self.db, self.user.id)
        provider = get_market_provider(self.db, self.user.id, self.settings, pref, self.market_factory)
        info = provider.connection_info()
        if not info.get("connected"):
            raise EngineError(
                "Connect a Groww or Angel One account before loading market data.",
                "BROKER_NOT_CONNECTED", 409,
            )
        return provider

    def _expire_sessions(self, pref: TradingPreference) -> List[TradingSession]:
        now = self._naive_now()
        rows = self.db.scalars(select(TradingSession).where(
            TradingSession.user_id == self.user.id, TradingSession.status == "active")).all()
        expired: List[TradingSession] = []
        for row in rows:
            if row.expires_at is not None and row.expires_at <= now:
                row.status = "expired"
                row.stopped_at = now
                row.stop_reason = "SESSION_EXPIRED"
                expired.append(row)
                audit_service.audit(self.db, self.user.id, "session.expired", "trading_session", str(row.id),
                                    {"reason": "SESSION_EXPIRED"})
                audit_service.activity(self.db, self.user.id, "session_expired",
                                       "Authorized trading session expired. Automated orders are disabled.",
                                       "warning", {"session_id": row.id})
        if expired:
            self.db.flush()
        return expired

    def _active_session(self, pref: Optional[TradingPreference] = None) -> Optional[TradingSession]:
        pref = pref or get_preference(self.db, self.user.id)
        self._expire_sessions(pref)
        now = self._naive_now()
        row = self.db.scalar(select(TradingSession).where(
            TradingSession.user_id == self.user.id, TradingSession.status == "active",
            TradingSession.expires_at > now).order_by(TradingSession.id.desc()))
        return row

    def _counters(self) -> Dict[str, int]:
        now_ist = self._now().astimezone(IST)
        start_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
        start = to_naive_utc(start_ist)
        end = self._naive_now()
        orders_today = self.db.scalar(select(func.count(Order.id)).where(
            Order.user_id == self.user.id, Order.created_at >= start, Order.created_at <= end)) or 0
        buys_today = self.db.scalar(select(func.count(Execution.id)).join(Order, Execution.order_id == Order.id)
                                    .where(Execution.user_id == self.user.id, Order.side == "BUY",
                                           Execution.executed_at >= start, Execution.executed_at <= end)) or 0
        exits_today = self.db.scalar(select(func.count(Execution.id)).join(Order, Execution.order_id == Order.id)
                                     .where(Execution.user_id == self.user.id, Order.side == "SELL",
                                            Execution.executed_at >= start, Execution.executed_at <= end)) or 0
        closed_today = self.db.scalar(select(func.count(Position.id)).where(
            Position.user_id == self.user.id, Position.status == "closed",
            Position.closed_at >= start, Position.closed_at <= end)) or 0
        return {"orders_today": int(orders_today), "trades_today": int(buys_today),
                "buys_today": int(buys_today), "exits_today": int(exits_today),
                "closed_today": int(closed_today)}

    def _entry_window_open(self, config: Dict[str, Any]) -> bool:
        if config.get("simulation_mode"):
            return True
        local = self._now().astimezone(IST)
        minute = local.hour * 60 + local.minute
        return _minutes(config["trading_start"]) <= minute <= _minutes(config["no_new_entries_after"])

    def _risk_failed(self, message: str, code: str, reasons: List[str], details: Optional[Dict[str, Any]] = None,
                     symbol: Optional[str] = None) -> None:
        audit_service.activity(self.db, self.user.id, "risk_failed", message, "warning",
                               {"symbol": symbol, "reasons": reasons, **(details or {})})

    def _create_proposal(self, analysis_id: Optional[int], pref: TradingPreference, *,
                         symbol: str, side: str, qty: int, price: float,
                         stop_price: Optional[float], target_price: Optional[float],
                         estimated_charges: float, risk_reward: Optional[float], status: str,
                         reason: str, explanation: Dict[str, Any],
                         exit_reason: Optional[str] = None,
                         decided_by: Optional[str] = None) -> OrderProposal:
        now = self._naive_now()
        prop = OrderProposal(
            user_id=self.user.id, analysis_id=analysis_id, symbol=symbol.upper(), side=side.upper(),
            qty=int(qty), price=round(float(price), 2), stop_price=stop_price, target_price=target_price,
            estimated_charges_inr=round(float(estimated_charges), 2), risk_reward=risk_reward,
            status=status, mode=pref.mode, reason=str(reason)[:500], exit_reason=exit_reason,
            explanation_json=explanation or {}, created_at=now,
            decided_at=now if status != "proposed" else None, decided_by=decided_by,
        )
        self.db.add(prop)
        self.db.flush()
        return prop

    # ------------------------------------------------------------------ session authorization

    def authorize_session(self, *, typed_yes: str, broker: str, duration_minutes: int,
                          max_capital_inr: Optional[float] = None, max_loss_inr: Optional[float] = None,
                          max_trades_per_day: Optional[int] = None,
                          symbols: Optional[List[str]] = None, ip: Optional[str] = None) -> TradingSession:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            self._expire_sessions(pref)
            if str(typed_yes or "").strip().lower() != "yes":
                raise EngineError("Type yes to authorize this one trading session.", "EXPLICIT_YES_REQUIRED", 422)
            if pref.mode != "automation":
                raise EngineError("Select Bounded Automation mode before authorizing a session.",
                                  "AUTOMATION_MODE_REQUIRED", 409)
            if pref.emergency_stop:
                raise EngineError("Emergency stop is active. Reset it before authorizing a session.",
                                  "EMERGENCY_STOP_ACTIVE", 409)
            broker_key = str(broker or "").strip().lower()
            config = preference_config(pref)
            simulation = bool(config.get("simulation_mode"))
            if simulation:
                if broker_key != "simulator":
                    raise EngineError("Practice simulator mode needs the simulator broker for the session.",
                                      "BROKER_MISMATCH", 409)
                conn = None
            else:
                if broker_key == "simulator":
                    raise EngineError("Turn on Practice simulator mode before using simulated market data.",
                                      "SIMULATION_NOT_ENABLED", 409)
                if broker_key not in registry.ADAPTERS:
                    raise EngineError("Choose a supported broker.", "BROKER_UNSUPPORTED", 422)
                conn = get_connection(self.db, self.user.id, broker_key)
                if conn is None or effective_status(conn, self.settings) != "connected":
                    raise EngineError("Connect %s and verify the account first."
                                      % registry.ADAPTERS[broker_key].name, "BROKER_NOT_CONNECTED", 409)
                if pref.selected_broker and pref.selected_broker != broker_key:
                    raise EngineError("The session broker must match the selected broker.",
                                      "BROKER_MISMATCH", 409)
            plan = build_plan(config)
            provider = self._provider(pref)
            market = provider.market_state()
            if not (market.get("is_open") and market.get("status") == "OPEN"):
                raise EngineError("NSE is closed. Authorize a session while the market is open.",
                                  "MARKET_CLOSED", 409)
            try:
                duration = int(duration_minutes)
            except (TypeError, ValueError):
                raise EngineError("Duration must be 5 to 240 minutes.", "INVALID_DURATION", 422)
            if isinstance(duration_minutes, bool) or duration < 5 or duration > 240:
                raise EngineError("Duration must be 5 to 240 minutes.", "INVALID_DURATION", 422)
            cap = float(config["max_capital_inr"]) if max_capital_inr is None else float(max_capital_inr)
            if not (0 < cap <= float(config["max_capital_inr"]) + 1e-9):
                raise EngineError("Session capital must be above 0 and at most the configured capital.",
                                  "INVALID_SESSION_LIMIT", 422)
            loss_cap = float(min(config["daily_loss_limit_inr"], plan["daily_loss_limit_inr"])) \
                if max_loss_inr is None else float(max_loss_inr)
            if not (0 < loss_cap <= float(config["daily_loss_limit_inr"]) + 1e-9):
                raise EngineError("Session loss limit must be above 0 and at most the daily loss limit.",
                                  "INVALID_SESSION_LIMIT", 422)
            trades = int(config["max_trades_per_day"]) if max_trades_per_day is None else int(max_trades_per_day)
            if trades < 1 or trades > int(config["max_trades_per_day"]):
                raise EngineError("Session trade limit must be 1 to the configured maximum.",
                                  "INVALID_SESSION_LIMIT", 422)
            sym_list: List[str] = []
            for raw in symbols or []:
                sym = clean_symbol(raw)
                if sym:
                    sym_list.append(sym)
            if len(sym_list) > 20:
                raise EngineError("A session can name at most 20 symbols.", "INVALID_SESSION_LIMIT", 422)

            now = self._now()
            close = parse_timestamp(market.get("session_close_utc"))
            expires = now + timedelta(minutes=duration)
            if close is not None and expires > close:
                expires = close
            if expires <= now + timedelta(seconds=30):
                raise EngineError("Too little time remains in the NSE session to authorize automation.",
                                  "MARKET_CLOSED", 409)
            session = TradingSession(
                user_id=self.user.id, broker_connection_id=conn.id if conn is not None else None,
                broker=broker_key,
                mode="automation", paper=True, status="active", authorized_by=self.user.name,
                authorized_at=to_naive_utc(now), expires_at=to_naive_utc(expires),
                live_execution_enabled=False,
                limits_json={
                    "max_capital_inr": round(cap, 2), "max_loss_inr": round(loss_cap, 2),
                    "max_trades_per_day": trades, "symbols": list(dict.fromkeys(sym_list)),
                    "duration_minutes": duration, "explicit_yes": True,
                },
            )
            if broker_key != "simulator":
                pref.selected_broker = broker_key
            self.db.add(session)
            self.db.flush()
            audit_service.audit(self.db, self.user.id, "session.authorized", "trading_session", str(session.id),
                                {"broker": broker_key, "limits": session.limits_json,
                                 "expires_at": iso_utc(session.expires_at)}, ip=ip)
            audit_service.activity(
                self.db, self.user.id, "session_authorized",
                "Bounded paper automation authorized on %s until %s IST. Live execution stays disabled."
                % (getattr(registry.ADAPTERS.get(broker_key), "name", "Simulator (practice data)"),
                   expires.astimezone(IST).strftime("%H:%M")),
                "success", {"session_id": session.id, "expires_at": iso_utc(session.expires_at)},
            )
            return session

    def revoke_session(self, session_id: int, reason: str = "USER_REVOKED") -> TradingSession:
        with self._execution_lock():
            row = self.db.get(TradingSession, session_id)
            if row is None or row.user_id != self.user.id:
                raise NotFoundError("Trading session not found.", "SESSION_NOT_FOUND")
            if row.status == "active":
                row.status = "revoked"
                row.stopped_at = self._naive_now()
                row.stop_reason = reason
                audit_service.audit(self.db, self.user.id, "session.revoked", "trading_session", str(row.id),
                                    {"reason": reason})
                audit_service.activity(self.db, self.user.id, "automation_stopped",
                                       "Authorized trading session stopped by the user.", "warning",
                                       {"session_id": row.id})
            return row

    def stop_automation(self) -> Dict[str, Any]:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            self._expire_sessions(pref)
            rows = self.db.scalars(select(TradingSession).where(
                TradingSession.user_id == self.user.id, TradingSession.status == "active")).all()
            for row in rows:
                row.status = "revoked"
                row.stopped_at = self._naive_now()
                row.stop_reason = "USER_STOPPED"
            audit_service.audit(self.db, self.user.id, "automation.stopped", "trading_session", None,
                                {"sessions_stopped": len(rows)})
            audit_service.activity(self.db, self.user.id, "automation_stopped",
                                   "Automation stopped. A new session authorization is needed to resume.",
                                   "warning", {"sessions_stopped": len(rows)})
            return {"stopped_sessions": len(rows), "active_session": None}

    def pause_engine(self) -> TradingPreference:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            if not pref.engine_paused:
                pref.engine_paused = True
                audit_service.audit(self.db, self.user.id, "engine.paused", "trading_preference", None, {})
                audit_service.activity(self.db, self.user.id, "engine_paused",
                                       "AI analysis and automation paused. Open positions are still marked on monitor.",
                                       "warning")
            return pref

    def resume_engine(self) -> TradingPreference:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            if pref.engine_paused:
                pref.engine_paused = False
                audit_service.audit(self.db, self.user.id, "engine.resumed", "trading_preference", None, {})
                audit_service.activity(self.db, self.user.id, "engine_resumed",
                                       "AI analysis resumed. Session authorization is still required for automation.",
                                       "info")
            return pref

    def emergency_stop(self, ip: Optional[str] = None) -> Dict[str, Any]:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            now = self._naive_now()
            pref.emergency_stop = True
            pref.emergency_stop_at = now
            self._expire_sessions(pref)
            sessions = self.db.scalars(select(TradingSession).where(
                TradingSession.user_id == self.user.id, TradingSession.status == "active")).all()
            for row in sessions:
                row.status = "revoked"
                row.stopped_at = now
                row.stop_reason = "EMERGENCY_STOP"
            cancelled = paper.cancel_open_paper_orders(self.db, self.user.id, "EMERGENCY_STOP", now)
            props = self.db.scalars(select(OrderProposal).where(
                OrderProposal.user_id == self.user.id,
                OrderProposal.status.in_(("proposed", "approved")))).all()
            for p in props:
                p.status = "expired"
                p.reason = ((p.reason or "") + " [EMERGENCY_STOP]")[:500]
                p.decided_at = now
                p.decided_by = "emergency_stop"
            audit_service.audit(self.db, self.user.id, "emergency_stop.activated", "trading_preference", None,
                                {"sessions_revoked": len(sessions), "orders_cancelled": cancelled}, ip=ip)
            audit_service.activity(
                self.db, self.user.id, "emergency_stop_activated",
                "EMERGENCY STOP ACTIVE. All new order submissions are disabled immediately.", "critical",
                {"sessions_revoked": len(sessions), "orders_cancelled": cancelled},
            )
            return {
                "emergency_stop": True,
                "sessions_revoked": len(sessions),
                "orders_cancelled": cancelled,
                "proposals_expired": len(props),
                "new_orders_allowed": False,
                "note": "New order submissions are blocked. Existing positions are not sold automatically.",
            }

    def reset_emergency_stop(self, confirm: str, ip: Optional[str] = None) -> Dict[str, Any]:
        with self._execution_lock():
            if str(confirm or "").strip() != "RESET":
                raise EngineError("Type RESET to clear the emergency stop.", "CONFIRM_REQUIRED", 422)
            pref = get_preference(self.db, self.user.id)
            was_active = bool(pref.emergency_stop)
            pref.emergency_stop = False
            pref.emergency_stop_at = None
            audit_service.audit(self.db, self.user.id, "emergency_stop.reset", "trading_preference", None,
                                {"was_active": was_active}, ip=ip)
            audit_service.activity(self.db, self.user.id, "emergency_stop_reset",
                                   "Emergency stop cleared. Automation stays disarmed until a new session is authorized.",
                                   "warning")
            return {"emergency_stop": False, "new_orders_allowed": True,
                    "automation_active": False}

    # ------------------------------------------------------------------ scanning

    def run_scan(self) -> Dict[str, Any]:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            if pref.engine_paused:
                raise EngineError("AI is paused. Resume analysis before starting a scan.", "ENGINE_PAUSED", 409)
            self._expire_sessions(pref)
            config = preference_config(pref)
            state = account_state(self.db, self.user.id, self.settings, pref)
            counters = self._counters()
            provider = self._provider(pref)
            market = provider.market_state()
            audit_service.activity(self.db, self.user.id, "market_scan_started",
                                   "Market scan started for NSE cash equities.", "info",
                                   {"mode": pref.mode, "source": provider.source})
            symbols = universe(self.settings.universe_scan_limit)
            discovery = discover_opportunities(
                provider, config, state, self.settings, symbols, counters=counters,
                emergency_stop=pref.emergency_stop, max_proposals=3,
            )
            now = self._now()
            data_as_of = parse_timestamp(discovery.get("data_as_of"))
            analysis = AiAnalysis(
                user_id=self.user.id, created_at=self._naive_now(), mode=pref.mode, status="running",
                data_source=discovery.get("source"), data_as_of=to_naive_utc(data_as_of) if data_as_of else None,
                data_fresh=bool(discovery.get("data_fresh")), market_open=bool(discovery.get("market_open")),
                summary=discovery.get("summary"), candidates_total=discovery.get("candidates_total", 0),
                eligible_count=discovery.get("eligible_count", 0), payload_json=discovery,
            )
            self.db.add(analysis)
            self.db.flush()

            audit_service.activity(
                self.db, self.user.id, "stocks_discovered",
                "Scan complete: %d signal candidates from %d symbols, %d eligible."
                % (discovery.get("signal_candidates", 0), discovery.get("fetched", 0),
                   discovery.get("eligible_count", 0)),
                "info", {"analysis_id": analysis.id, "eligible": discovery.get("eligible_count", 0)},
            )
            if symbols and discovery.get("fetched", 0) == 0 and discovery.get("fetch_errors", 0) >= len(symbols):
                message = "Market data is unavailable from the broker. No trading decision was made."
                risk.record_risk_event(self.db, self.user.id, "data_unavailable", None, False,
                                       ["DATA_UNAVAILABLE"], {"source": discovery.get("source")})
                audit_service.activity(self.db, self.user.id, "data_unavailable", message, "warning",
                                       {"source": discovery.get("source")})
                self.db.commit()
                raise EngineError(message, "DATA_UNAVAILABLE", 503, {"reasons": ["DATA_UNAVAILABLE"]})
            for rej in discovery.get("rejected", [])[:6]:
                audit_service.activity(
                    self.db, self.user.id, "opportunity_rejected",
                    "%s rejected: %s" % (rej["symbol"], ", ".join(rej.get("reasons", [])[:3])),
                    "info", {"analysis_id": analysis.id, "symbol": rej["symbol"],
                             "reasons": rej.get("reasons", [])},
                )
            audit_service.activity(self.db, self.user.id, "analysis_completed", discovery.get("summary", ""),
                                   "success" if discovery.get("eligible_count") else "info",
                                   {"analysis_id": analysis.id, "eligible": discovery.get("eligible_count", 0)})

            proposals: List[OrderProposal] = []
            orders: List[Order] = []
            auto_executed = 0
            selected = [o for o in discovery.get("opportunities", []) if o.get("selected_for_proposal")]
            session = self._active_session(pref) if pref.mode == "automation" else None

            if pref.mode == "approval":
                for opp in selected:
                    prop = self._propose_from_opportunity(analysis.id, pref, opp)
                    if prop is not None:
                        proposals.append(prop)
            elif pref.mode == "automation":
                if session is not None and not pref.emergency_stop:
                    for opp in selected:
                        result = self._auto_execute_opportunity(analysis.id, pref, opp, session)
                        if result["proposal"] is not None:
                            proposals.append(result["proposal"])
                        if result["order"] is not None:
                            orders.append(result["order"])
                            if result["order"].status in ("filled", "partial"):
                                auto_executed += 1
                        if not self._active_session(pref):
                            break
                elif session is None and selected:
                    audit_service.activity(
                        self.db, self.user.id, "session_required",
                        "Automation mode needs an authorized trading session before any order can be placed.",
                        "warning", {"analysis_id": analysis.id, "candidates": len(selected)},
                    )

            if not discovery.get("tradable"):
                analysis.status = "blocked"
            elif not discovery.get("eligible_count"):
                analysis.status = "no_opportunities"
            elif pref.mode == "analysis":
                analysis.status = "analysis_only"
            elif pref.mode == "automation" and session is None:
                analysis.status = "awaiting_session"
            elif auto_executed:
                analysis.status = "executed"
            elif proposals:
                analysis.status = "proposed"
            else:
                analysis.status = "analysis_complete"
            self.db.flush()
            new_state = account_state(self.db, self.user.id, self.settings, pref, roll=False)
            create_snapshot(self.db, self.user.id, new_state)
            return {
                "analysis": serialize_analysis(analysis),
                "proposals": [serialize_proposal(p) for p in proposals],
                "orders": [serialize_order(o) for o in orders],
                "auto_executed": auto_executed,
                "session": serialize_session(session, self._now()) if session is not None else None,
                "new_entries_allowed": bool(new_state["new_entries_allowed"]),
                "global_blocks": discovery.get("global_blocks", []),
            }

    def _propose_from_opportunity(self, analysis_id: int, pref: TradingPreference,
                                  opp: Dict[str, Any]) -> Optional[OrderProposal]:
        config = preference_config(pref)
        state = account_state(self.db, self.user.id, self.settings, pref)
        counters = self._counters()
        proposed = opp["proposed"]
        check = validate_new_entry(
            self.db, self.user.id, config, state, opp["symbol"], int(proposed["qty"]),
            float(proposed["entry_price"]), float(proposed["stop_loss"]), float(proposed["take_profit"]),
            data_fresh=bool(opp.get("allowed")), market_open=True,
            emergency_stop=pref.emergency_stop, orders_today=counters["orders_today"],
            trades_today=counters["trades_today"],
        )
        if not check["allowed"]:
            self._risk_failed("%s entry blocked: %s" % (opp["symbol"], ", ".join(check["reasons"])),
                              "RISK_BLOCKED", check["reasons"], check["checks"], opp["symbol"])
            return None
        prop = self._create_proposal(
            analysis_id, pref, symbol=opp["symbol"], side="BUY", qty=int(proposed["qty"]),
            price=float(proposed["entry_price"]), stop_price=float(proposed["stop_loss"]),
            target_price=float(proposed["take_profit"]),
            estimated_charges=float(proposed.get("estimated_charges_inr") or 0.0),
            risk_reward=float(proposed.get("risk_reward") or 0.0), status="proposed",
            reason="AI breakout candidate: " + " ".join(opp.get("reasons", [])[:3]),
            explanation={"reasons": opp.get("reasons", []), "indicators": opp.get("indicators", {}),
                         "score": opp.get("score"), "rank": opp.get("rank"), "strategy": opp.get("signal")},
        )
        audit_service.activity(
            self.db, self.user.id, "trade_proposed",
            "Proposed BUY %d %s at %.2f, stop %.2f, target %.2f. Waiting for approval."
            % (prop.qty, prop.symbol, prop.price, prop.stop_price or 0.0, prop.target_price or 0.0),
            "info", {"proposal_id": prop.id, "symbol": prop.symbol, "analysis_id": analysis_id},
        )
        audit_service.activity(
            self.db, self.user.id, "risk_passed",
            "%s passed backend risk validation." % prop.symbol, "success",
            {"proposal_id": prop.id, "symbol": prop.symbol, "checks": check["checks"]},
        )
        risk.record_risk_event(self.db, self.user.id, "proposal_created", prop.symbol, True, [], check["checks"])
        return prop

    def _session_allows(self, session: TradingSession, opp: Dict[str, Any], state: Dict[str, Any],
                        counters: Dict[str, int]) -> List[str]:
        limits = session.limits_json or {}
        reasons: List[str] = []
        allowed_symbols = limits.get("symbols") or []
        if allowed_symbols and opp["symbol"].upper() not in [s.upper() for s in allowed_symbols]:
            reasons.append("SESSION_SYMBOL_NOT_ALLOWED")
        if counters["buys_today"] >= int(limits.get("max_trades_per_day", 0)):
            reasons.append("SESSION_MAX_TRADES")
        proposed = opp["proposed"]
        value = float(proposed["entry_price"]) * int(proposed["qty"])
        if float(state["exposure_inr"]) + value > float(limits.get("max_capital_inr", 0.0)) + 1e-6:
            reasons.append("SESSION_CAPITAL_LIMIT")
        planned_loss = float(proposed.get("planned_max_loss_inr") or 0.0)
        max_loss = float(limits.get("max_loss_inr", 0.0))
        if float(state["net_pnl_inr"]) - planned_loss < -max_loss - 1e-6:
            reasons.append("SESSION_LOSS_BUDGET")
        return reasons

    def _auto_execute_opportunity(self, analysis_id: int, pref: TradingPreference, opp: Dict[str, Any],
                                  session: TradingSession) -> Dict[str, Any]:
        state = account_state(self.db, self.user.id, self.settings, pref)
        counters = self._counters()
        proposed = opp["proposed"]
        session_blocks = self._session_allows(session, opp, state, counters)
        if session_blocks:
            prop = self._create_proposal(
                analysis_id, pref, symbol=opp["symbol"], side="BUY", qty=int(proposed["qty"]),
                price=float(proposed["entry_price"]), stop_price=float(proposed["stop_loss"]),
                target_price=float(proposed["take_profit"]),
                estimated_charges=float(proposed.get("estimated_charges_inr") or 0.0),
                risk_reward=float(proposed.get("risk_reward") or 0.0), status="blocked",
                reason="Session limit blocked entry: " + ", ".join(session_blocks),
                explanation={"reasons": opp.get("reasons", []), "indicators": opp.get("indicators", {})},
                decided_by="automation",
            )
            self._risk_failed("%s blocked by session limits: %s" % (opp["symbol"], ", ".join(session_blocks)),
                              "SESSION_LIMIT_BLOCKED", session_blocks, None, opp["symbol"])
            return {"proposal": prop, "order": None}
        prop = self._create_proposal(
            analysis_id, pref, symbol=opp["symbol"], side="BUY", qty=int(proposed["qty"]),
            price=float(proposed["entry_price"]), stop_price=float(proposed["stop_loss"]),
            target_price=float(proposed["take_profit"]),
            estimated_charges=float(proposed.get("estimated_charges_inr") or 0.0),
            risk_reward=float(proposed.get("risk_reward") or 0.0), status="approved",
            reason="Authorized automation session #%d: AI breakout candidate." % session.id,
            explanation={"reasons": opp.get("reasons", []), "indicators": opp.get("indicators", {}),
                         "score": opp.get("score"), "rank": opp.get("rank"), "session_id": session.id},
            decided_by="authorized_session",
        )
        audit_service.activity(
            self.db, self.user.id, "trade_proposed",
            "Automation selected BUY %d %s at %.2f inside session #%d."
            % (prop.qty, prop.symbol, prop.price, session.id), "info",
            {"proposal_id": prop.id, "symbol": prop.symbol, "session_id": session.id},
        )
        try:
            order = self._submit_order(
                pref, symbol=prop.symbol, side="BUY", qty=prop.qty, price=prop.price,
                stop_price=prop.stop_price, target_price=prop.target_price,
                reason=prop.reason or "", exit_reason=None, mode="automation",
                proposal=prop, session=session, idempotency_key="proposal-%d" % prop.id,
            )
            return {"proposal": prop, "order": order}
        except EngineError as exc:
            prop.status = "blocked"
            prop.reason = ((prop.reason or "") + " [%s]" % exc.code)[:500]
            audit_service.activity(self.db, self.user.id, "risk_failed",
                                   "%s blocked before submission: %s" % (prop.symbol, exc.message),
                                   "warning", {"symbol": prop.symbol, "reasons": exc.details.get("reasons", [])})
            return {"proposal": prop, "order": None}

    # ------------------------------------------------------------------ order submission

    def _submit_order(self, *args, **kwargs) -> Order:
        with self._execution_lock():
            return self._submit_order_inner(*args, **kwargs)

    def _submit_order_inner(self, pref: TradingPreference, *, symbol: str, side: str, qty: int, price: float,
                      stop_price: Optional[float], target_price: Optional[float], reason: str,
                      exit_reason: Optional[str], mode: str, proposal: Optional[OrderProposal] = None,
                      session: Optional[TradingSession] = None, idempotency_key: Optional[str] = None,
                      quote: Optional[Dict[str, Any]] = None, fill_ratio: float = 1.0) -> Order:
        symbol = clean_symbol(symbol)
        side = str(side).upper()
        if side not in ("BUY", "SELL"):
            raise EngineError("Only BUY and SELL are supported.", "INVALID_SIDE", 422)
        if pref.emergency_stop:
            self._risk_failed("Order blocked: emergency stop is active.", "EMERGENCY_STOP", ["EMERGENCY_STOP"],
                              None, symbol)
            raise EngineError("Emergency stop is active. New order submissions are disabled.",
                              "EMERGENCY_STOP_ACTIVE", 409, {"reasons": ["EMERGENCY_STOP"]})
        if pref.paper is not True:
            raise EngineError("Live execution is disabled. Paper mode is required.",
                              "LIVE_EXECUTION_DISABLED", 409)
        config = preference_config(pref)
        plan = build_plan(config)

        if idempotency_key:
            existing = self.db.scalar(select(Order).where(Order.idempotency_key == idempotency_key))
            if existing is not None:
                return existing
        active = self.db.scalar(select(Order).where(
            Order.user_id == self.user.id, Order.symbol == symbol,
            Order.status.in_(("pending", "submitted", "partial"))))
        if active is not None:
            raise EngineError("A duplicate active order exists for %s." % symbol,
                              "DUPLICATE_ACTIVE_ORDER", 409)

        state = account_state(self.db, self.user.id, self.settings, pref)
        counters = self._counters()
        provider = self._provider(pref)
        market = provider.market_state()
        market_open = bool(market.get("is_open")) and market.get("status") == "OPEN"

        if quote is None:
            try:
                quote = provider.fetch_quotes([symbol]).get(symbol)
            except (BrokerError, AppError) as exc:
                raise EngineError("Market data unavailable: %s" % getattr(exc, "message", str(exc)),
                                  "DATA_UNAVAILABLE", 503)
        if not quote or not quote.get("fresh"):
            self._risk_failed("No fresh quote for %s. Order blocked." % symbol, "DATA_STALE", ["DATA_STALE"],
                              None, symbol)
            raise EngineError("No fresh quote is available for %s. Order submission is disabled on stale data."
                              % symbol, "DATA_STALE", 409, {"reasons": ["DATA_STALE"]})

        if side == "BUY":
            reasons: List[str] = []
            if not market_open:
                reasons.append("MARKET_CLOSED")
            if not self._entry_window_open(config):
                reasons.append("OUTSIDE_ENTRY_WINDOW")
            if reasons:
                self._risk_failed("Entry blocked for %s: %s" % (symbol, ", ".join(reasons)),
                                  "RISK_BLOCKED", reasons, None, symbol)
                raise EngineError("Entry blocked: %s." % ", ".join(reasons), "RISK_BLOCKED", 409,
                                  {"reasons": reasons})
            check = validate_new_entry(
                self.db, self.user.id, config, state, symbol, int(qty), float(quote["price"]),
                float(stop_price), float(target_price), now=self._now(), data_fresh=True, market_open=True,
                emergency_stop=pref.emergency_stop, orders_today=counters["orders_today"],
                trades_today=counters["trades_today"],
            )
            if not check["allowed"]:
                self._risk_failed("Risk blocked %s entry: %s" % (symbol, ", ".join(check["reasons"])),
                                  "RISK_BLOCKED", check["reasons"], check["checks"], symbol)
                raise EngineError("Risk check blocked this order: %s." % ", ".join(check["reasons"]),
                                  "RISK_BLOCKED", 409, {"reasons": check["reasons"], "checks": check["checks"]})
            if session is not None:
                limits = session.limits_json or {}
                allowed_symbols = limits.get("symbols") or []
                session_reasons: List[str] = []
                if allowed_symbols and symbol not in [s.upper() for s in allowed_symbols]:
                    session_reasons.append("SESSION_SYMBOL_NOT_ALLOWED")
                if counters["buys_today"] >= int(limits.get("max_trades_per_day", 0)):
                    session_reasons.append("SESSION_MAX_TRADES")
                order_value = float(quote["price"]) * int(qty)
                if float(state["exposure_inr"]) + order_value > float(limits.get("max_capital_inr", 0.0)) + 1e-6:
                    session_reasons.append("SESSION_CAPITAL_LIMIT")
                planned = (float(quote["price"]) - float(stop_price)) * int(qty) + float(
                    check["checks"].get("estimated_charges_inr") or 0.0)
                if float(state["net_pnl_inr"]) - planned < -float(limits.get("max_loss_inr", 0.0)) - 1e-6:
                    session_reasons.append("SESSION_LOSS_BUDGET")
                if session_reasons:
                    self._risk_failed("Session limits blocked %s: %s" % (symbol, ", ".join(session_reasons)),
                                      "SESSION_LIMIT_BLOCKED", session_reasons, None, symbol)
                    raise EngineError("Session limits blocked this order: %s." % ", ".join(session_reasons),
                                      "SESSION_LIMIT_BLOCKED", 409, {"reasons": session_reasons})
            # Estimated adverse paper fill must still fit inside the slot cap, cash and exposure.
            expected_fill = round(round_to_tick(
                PROFILE, float(quote["price"]) * (1.0 + self.settings.paper_slippage_bps / 10000.0)), 2)
            buy_charge = charges_core.side_charges("buy", int(qty) * expected_fill, "MIS")
            sell_charge = charges_core.side_charges("sell", int(qty) * float(stop_price), "MIS")
            outlay = round(int(qty) * expected_fill + buy_charge["total_inr"] + sell_charge["total_inr"], 2)
            cap_reasons: List[str] = []
            if outlay > float(plan["max_per_slot_inr"]) + 1e-6:
                cap_reasons.append("SLOT_CAP_EXCEEDED")
            if int(qty) * expected_fill + buy_charge["total_inr"] > float(state["available_cash_inr"]) + 1e-6:
                cap_reasons.append("INSUFFICIENT_CASH")
            if int(qty) * expected_fill > float(config["max_exposure_inr"]) + float(state["invested_inr"]) + 1e-6:
                cap_reasons.append("MAX_EXPOSURE_EXCEEDED")
            if cap_reasons:
                self._risk_failed("Order blocked for %s: %s" % (symbol, ", ".join(cap_reasons)),
                                  "RISK_BLOCKED", cap_reasons, {"outlay_inr": outlay}, symbol)
                raise EngineError("Risk check blocked this order: %s." % ", ".join(cap_reasons),
                                  "RISK_BLOCKED", 409, {"reasons": cap_reasons})
        else:
            if not market_open:
                self._risk_failed("Exit blocked for %s: MARKET_CLOSED" % symbol, "RISK_BLOCKED",
                                  ["MARKET_CLOSED"], None, symbol)
                raise EngineError("Exit blocked: NSE is closed.", "RISK_BLOCKED", 409,
                                  {"reasons": ["MARKET_CLOSED"]})
            check = validate_exit(self.db, self.user.id, state, symbol, int(qty),
                                  emergency_stop=pref.emergency_stop)
            if not check["allowed"]:
                self._risk_failed("Risk blocked %s exit: %s" % (symbol, ", ".join(check["reasons"])),
                                  "RISK_BLOCKED", check["reasons"], None, symbol)
                raise EngineError("Risk check blocked this exit: %s." % ", ".join(check["reasons"]),
                                  "RISK_BLOCKED", 409, {"reasons": check["reasons"]})

        conn = provider.connection() if hasattr(provider, "connection") else None
        now = self._now()
        order = Order(
            user_id=self.user.id, proposal_id=proposal.id if proposal else None,
            broker_connection_id=getattr(conn, "id", None), broker="paper-simulator",
            order_ref="dtw-" + uuid.uuid4().hex[:24], mode="paper",
            symbol=symbol, exchange="NSE", segment="CASH", product="MIS", side=side, order_type="MARKET",
            qty=int(qty), price=round(float(quote["price"]), 2), stop_price=stop_price,
            target_price=target_price, status="pending", filled_qty=0,
            charges_estimated_inr=0.0, exit_reason=exit_reason, reason=str(reason)[:500],
            idempotency_key=idempotency_key, created_at=to_naive_utc(now),
            submitted_at=to_naive_utc(now), updated_at=to_naive_utc(now),
        )
        self.db.add(order)
        self.db.flush()
        audit_service.activity(self.db, self.user.id, "order_submitted",
                               "Paper %s order submitted: %d %s." % (side, int(qty), symbol), "info",
                               {"order_id": order.id, "order_ref": order.order_ref, "symbol": symbol})
        audit_service.audit(self.db, self.user.id, "order.submitted", "order", str(order.id),
                            {"symbol": symbol, "side": side, "qty": int(qty), "mode": "paper",
                             "order_ref": order.order_ref})
        account = get_or_create_account(self.db, self.user.id, self.settings, pref)
        try:
            fill = paper.fill_paper_order(
                self.db, account, order, float(quote["price"]), self.settings,
                fill_ratio=fill_ratio, now=now,
            )
        except paper.PaperReject as exc:
            order.status = "rejected"
            order.error = exc.reason
            order.updated_at = to_naive_utc(now)
            risk.record_risk_event(self.db, self.user.id, "order_rejected", symbol, False, [exc.reason],
                                   {"order_id": order.id})
            audit_service.activity(self.db, self.user.id, "order_rejected",
                                   "Paper order rejected for %s: %s." % (symbol, exc.reason), "warning",
                                   {"order_id": order.id, "symbol": symbol, "reason": exc.reason})
            audit_service.audit(self.db, self.user.id, "order.rejected", "order", str(order.id),
                                {"symbol": symbol, "reason": exc.reason})
            return order

        ex = fill["execution"]
        audit_service.activity(
            self.db, self.user.id,
            "order_filled" if order.status == "filled" else "order_partially_filled",
            "Paper %s %s %d %s at %.2f. Estimated charges INR %.2f." % (
                "filled" if order.status == "filled" else "partially filled", side,
                fill["fill_qty"], symbol, fill["fill_price"], fill["charges_inr"]),
            "success", {"order_id": order.id, "symbol": symbol, "fill_qty": fill["fill_qty"],
                        "fill_price": fill["fill_price"], "charges_inr": fill["charges_inr"]},
        )
        audit_service.audit(self.db, self.user.id, "order.filled", "order", str(order.id),
                            {"symbol": symbol, "side": side, "fill_qty": fill["fill_qty"],
                             "fill_price": fill["fill_price"], "status": order.status,
                             "execution_id": ex.id})
        if side == "BUY":
            audit_service.activity(self.db, self.user.id, "position_opened",
                                   "Open position in %s: %d shares at %.2f." % (
                                       symbol, fill["fill_qty"], fill["fill_price"]),
                                   "info", {"symbol": symbol, "qty": fill["fill_qty"]})
            if proposal is not None:
                proposal.status = "executed" if order.status == "filled" else "partially_executed"
        else:
            pos = fill["position"]
            if order.status == "filled" and pos.status == "closed":
                audit_service.activity(self.db, self.user.id, "position_closed",
                                       "Position %s closed. Realized gross P&L INR %.2f." % (
                                           symbol, fill["realized_gross_inr"]),
                                       "success" if fill["realized_gross_inr"] >= 0 else "warning",
                                       {"symbol": symbol, "realized_gross_inr": fill["realized_gross_inr"],
                                        "exit_reason": pos.exit_reason})
            if proposal is not None:
                proposal.status = "executed" if order.status == "filled" else "partially_executed"
        self.db.flush()
        new_state = account_state(self.db, self.user.id, self.settings, pref, roll=False)
        create_snapshot(self.db, self.user.id, new_state)
        return order

    # ------------------------------------------------------------------ proposals

    def approve_proposal(self, proposal_id: int, actor: Optional[str] = None) -> Dict[str, Any]:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            self._expire_sessions(pref)
            prop = self.db.get(OrderProposal, proposal_id)
            if prop is None or prop.user_id != self.user.id:
                raise NotFoundError("Trade proposal not found.", "PROPOSAL_NOT_FOUND")
            if prop.status != "proposed" and prop.status != "blocked":
                raise ConflictError("This proposal is already %s." % prop.status, "PROPOSAL_NOT_OPEN")
            if prop.status == "blocked":
                raise EngineError("This proposal was blocked by risk checks and cannot be approved.",
                                  "PROPOSAL_BLOCKED", 409)
            if pref.emergency_stop:
                raise EngineError("Emergency stop is active. New order submissions are disabled.",
                                  "EMERGENCY_STOP_ACTIVE", 409)
            if pref.engine_paused and prop.side == "BUY":
                raise EngineError("AI is paused. Resume before approving a new entry.", "ENGINE_PAUSED", 409)
            session: Optional[TradingSession] = None
            if prop.side == "BUY":
                if pref.mode == "analysis":
                    raise EngineError("Analysis Only mode cannot submit orders. Switch to Approval Required.",
                                      "MODE_ANALYSIS_ONLY", 409)
                if pref.mode == "automation":
                    session = self._active_session(pref)
                    if session is None:
                        raise EngineError("Automation mode needs an active authorized session to submit a buy.",
                                          "SESSION_REQUIRED", 409)
            now = self._naive_now()
            prop.status = "approved"
            prop.decided_at = now
            prop.decided_by = actor or self.user.name
            self.db.flush()
            try:
                order = self._submit_order(
                    pref, symbol=prop.symbol, side=prop.side, qty=prop.qty, price=prop.price,
                    stop_price=prop.stop_price, target_price=prop.target_price,
                    reason=prop.reason or "Human approved proposal", exit_reason=prop.exit_reason,
                    mode=pref.mode, proposal=prop, session=session,
                    idempotency_key="proposal-%d" % prop.id,
                )
            except EngineError as exc:
                prop.status = "blocked"
                prop.reason = ((prop.reason or "") + " [%s]" % exc.code)[:500]
                audit_service.audit(self.db, self.user.id, "proposal.blocked", "order_proposal",
                                    str(prop.id), {"reasons": exc.details.get("reasons", []), "code": exc.code})
                self.db.commit()
                raise
            if order.status == "rejected":
                prop.status = "rejected"
                prop.reason = ((prop.reason or "") + " [ORDER_REJECTED: %s]" % order.error)[:500]
                audit_service.audit(self.db, self.user.id, "proposal.rejected", "order_proposal",
                                    str(prop.id), {"reason": order.error})
                self.db.commit()
                raise EngineError("The paper order was rejected: %s." % order.error,
                                  "ORDER_REJECTED", 409, {"reasons": [order.error or "ORDER_REJECTED"]})
            audit_service.audit(self.db, self.user.id, "proposal.approved", "order_proposal", str(prop.id),
                                {"order_id": order.id, "status": order.status})
            return {"proposal": serialize_proposal(prop), "order": serialize_order(order)}

    def reject_proposal(self, proposal_id: int, actor: Optional[str] = None) -> Dict[str, Any]:
        with self._execution_lock():
            prop = self.db.get(OrderProposal, proposal_id)
            if prop is None or prop.user_id != self.user.id:
                raise NotFoundError("Trade proposal not found.", "PROPOSAL_NOT_FOUND")
            if prop.status not in ("proposed", "blocked"):
                raise ConflictError("This proposal is already %s." % prop.status, "PROPOSAL_NOT_OPEN")
            prop.status = "rejected"
            prop.decided_at = self._naive_now()
            prop.decided_by = actor or self.user.name
            audit_service.audit(self.db, self.user.id, "proposal.rejected", "order_proposal", str(prop.id),
                                {"decided_by": prop.decided_by})
            audit_service.activity(self.db, self.user.id, "trade_rejected",
                                   "Proposal for %s %s rejected by the user." % (prop.side, prop.symbol),
                                   "info", {"proposal_id": prop.id, "symbol": prop.symbol})
            return {"proposal": serialize_proposal(prop)}

    # ------------------------------------------------------------------ monitoring

    def _exit_signal(self, pos: Position, price: float, config: Dict[str, Any],
                     now: datetime) -> Optional[str]:
        if pos.stop_price is not None and price <= float(pos.stop_price) + 1e-9:
            return "STOP_LOSS"
        if pos.target_price is not None and price >= float(pos.target_price) - 1e-9:
            return "TAKE_PROFIT"
        opened = pos.opened_at
        if opened is not None and opened.tzinfo is None:
            opened = opened.replace(tzinfo=timezone.utc)
        if opened is not None:
            held = (now - opened).total_seconds() / 60.0
            if held >= float(config["max_holding_minutes"]):
                return "MAX_HOLDING_TIME"
        if not config.get("simulation_mode"):
            local = now.astimezone(IST)
            if local.hour * 60 + local.minute >= _minutes(config["trading_end"]):
                return "FLAT_BY_CLOSE"
        return None

    def monitor_positions(self) -> Dict[str, Any]:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            self._expire_sessions(pref)
            config = preference_config(pref)
            positions = open_positions(self.db, self.user.id)
            base = {"signals": [], "orders": [], "proposals": [], "error": None,
                    "positions": [serialize_position(p) for p in positions]}
            if not positions:
                return {**base, "message": "No open positions to monitor."}
            provider = self._provider(pref)
            now = self._now()
            symbols = [p.symbol for p in positions]
            try:
                quotes = provider.fetch_quotes(symbols)
            except (BrokerError, AppError) as exc:
                message = getattr(exc, "message", str(exc))
                risk.record_risk_event(self.db, self.user.id, "data_unavailable", None, False,
                                       ["DATA_UNAVAILABLE"], {"message": message})
                audit_service.activity(self.db, self.user.id, "data_unavailable",
                                       "Position monitor could not load quotes: %s. No exit decision was made."
                                       % message, "warning", {"symbols": symbols})
                return {**base, "error": message,
                        "message": "Quotes unavailable. No exit decision was made."}
            active = self._active_session(pref) if pref.mode == "automation" else None
            orders: List[Order] = []
            proposals: List[OrderProposal] = []
            signals: List[Dict[str, Any]] = []
            for pos in positions:
                quote = quotes.get(pos.symbol)
                if not quote or not quote.get("fresh"):
                    risk.record_risk_event(self.db, self.user.id, "data_stale", pos.symbol, False,
                                           ["DATA_STALE"], {"quote": quote})
                    audit_service.activity(self.db, self.user.id, "data_stale",
                                           "No fresh quote for %s. Stop and target checks are paused."
                                           % pos.symbol, "warning", {"symbol": pos.symbol})
                    continue
                price = float(quote["price"])
                pos.current_price = price
                pos.updated_at = to_naive_utc(now)
                reason = self._exit_signal(pos, price, config, now)
                if not reason:
                    continue
                signals.append({"symbol": pos.symbol, "price": price, "exit_reason": reason,
                                "qty": int(pos.qty), "stop_price": pos.stop_price,
                                "target_price": pos.target_price})
                existing_prop = self.db.scalar(select(OrderProposal).where(
                    OrderProposal.user_id == self.user.id, OrderProposal.symbol == pos.symbol,
                    OrderProposal.side == "SELL", OrderProposal.status == "proposed"))
                existing_order = self.db.scalar(select(Order).where(
                    Order.user_id == self.user.id, Order.symbol == pos.symbol, Order.side == "SELL",
                    Order.status.in_(("pending", "submitted", "partial"))))
                if reason in ("STOP_LOSS", "TAKE_PROFIT") and existing_prop is None and existing_order is None:
                    audit_service.activity(
                        self.db, self.user.id,
                        "stop_loss_triggered" if reason == "STOP_LOSS" else "take_profit_reached",
                        "%s %s for %s at %.2f." % (
                            "Stop-loss triggered" if reason == "STOP_LOSS" else "Take-profit reached",
                            reason.replace("_", " ").lower(), pos.symbol, price),
                        "warning" if reason == "STOP_LOSS" else "success",
                        {"symbol": pos.symbol, "price": price, "reason": reason},
                    )
                if pref.mode == "automation" and active is not None and not pref.emergency_stop \
                        and existing_order is None:
                    try:
                        order = self._submit_order(
                            pref, symbol=pos.symbol, side="SELL", qty=int(pos.qty), price=price,
                            stop_price=pos.stop_price, target_price=pos.target_price,
                            reason="Automated exit: %s" % reason, exit_reason=reason, mode="automation",
                            session=None, quote=quote,
                        )
                        orders.append(order)
                        if reason in ("STOP_LOSS", "TAKE_PROFIT"):
                            audit_service.activity(
                                self.db, self.user.id,
                                "stop_loss_triggered" if reason == "STOP_LOSS" else "take_profit_reached",
                                "Automated %s exit submitted for %s at %.2f." % (
                                    reason.replace("_", " ").lower(), pos.symbol, price),
                                "warning" if reason == "STOP_LOSS" else "success",
                                {"symbol": pos.symbol, "price": price, "order_id": order.id},
                            )
                        continue
                    except EngineError as exc:
                        audit_service.activity(
                            self.db, self.user.id, "risk_failed",
                            "Automated exit for %s was blocked: %s" % (pos.symbol, exc.message),
                            "warning", {"symbol": pos.symbol, "reasons": exc.details.get("reasons", [])},
                        )
                        existing_prop = None
                if pref.mode in ("approval", "automation") and not pref.emergency_stop \
                        and existing_prop is None:
                    prop = self._create_proposal(
                        None, pref, symbol=pos.symbol, side="SELL", qty=int(pos.qty), price=price,
                        stop_price=pos.stop_price, target_price=pos.target_price,
                        estimated_charges=0.0, risk_reward=None, status="proposed",
                        reason="Exit signal %s at %.2f." % (reason, price),
                        explanation={"exit_reason": reason, "price": price,
                                     "trigger": "monitor_positions"},
                        exit_reason=reason,
                    )
                    proposals.append(prop)
                    audit_service.activity(
                        self.db, self.user.id, "trade_proposed",
                        "Exit proposal for %d %s at %.2f (%s). Waiting for approval."
                        % (prop.qty, prop.symbol, prop.price, reason), "warning",
                        {"proposal_id": prop.id, "symbol": prop.symbol, "exit_reason": reason},
                    )
                elif pref.mode == "analysis":
                    audit_service.activity(
                        self.db, self.user.id, "exit_signal",
                        "Exit signal %s for %s at %.2f. Analysis Only mode made no order."
                        % (reason, pos.symbol, price), "info",
                        {"symbol": pos.symbol, "exit_reason": reason, "price": price},
                    )
            self.db.flush()
            state = account_state(self.db, self.user.id, self.settings, pref, roll=False)
            create_snapshot(self.db, self.user.id, state)
            remaining = open_positions(self.db, self.user.id)
            return {
                "signals": signals,
                "orders": [serialize_order(o) for o in orders],
                "proposals": [serialize_proposal(p) for p in proposals],
                "error": None,
                "positions": [serialize_position(p) for p in remaining],
                "message": "Monitor complete. %d open position(s) updated." % len(remaining),
            }

    def automation_tick(self) -> Dict[str, Any]:
        with self._execution_lock():
            pref = get_preference(self.db, self.user.id)
            self._expire_sessions(pref)
            if pref.emergency_stop:
                return {"status": "emergency_stop", "message": "Emergency stop is active."}
            if pref.engine_paused:
                return {"status": "paused", "message": "AI is paused."}
            if pref.mode != "automation":
                return {"status": "not_automation", "message": "Mode is not Bounded Automation."}
            session = self._active_session(pref)
            if session is None:
                return {"status": "no_session",
                        "message": "No active authorized session. Authorize a session to automate."}
            monitor = self.monitor_positions()
            active = self._active_session(pref)
            if active is None:
                return {"status": "session_expired", "monitor": monitor,
                        "message": "The session expired during monitoring. New orders are disabled."}
            scan = self.run_scan()
            return {
                "status": "ok",
                "session": serialize_session(active, self._now()),
                "monitor": monitor,
                "scan": scan,
            }

    # ------------------------------------------------------------------ status

    def engine_status(self) -> Dict[str, Any]:
        pref = get_preference(self.db, self.user.id)
        self._expire_sessions(pref)
        active = self._active_session(pref)
        try:
            provider = get_market_provider(self.db, self.user.id, self.settings, pref, self.market_factory)
            market = provider.market_state()
            conn_info = provider.connection_info()
        except Exception:
            market = {}
            conn_info = {"connected": False, "broker": None, "source": "none"}
        if pref.emergency_stop:
            state = "emergency_stop"
        elif not conn_info.get("connected"):
            state = "broker_disconnected"
        elif pref.engine_paused:
            state = "paused"
        elif pref.mode == "automation" and active is not None:
            state = "automation_active"
        elif pref.mode == "automation":
            state = "awaiting_session"
        elif pref.mode == "approval":
            state = "ready_for_approval"
        else:
            state = "analysis_only"
        return {
            "mode": pref.mode,
            "paper": True,
            "live_execution_enabled": False,
            "live_orders_allowed": False,
            "live_status_note": (
                "Live order submission is disabled pending broker permission and compliance verification. "
                "All orders on this platform are paper orders."
            ),
            "paused": bool(pref.engine_paused),
            "emergency_stop": bool(pref.emergency_stop),
            "emergency_stop_at": iso_utc(pref.emergency_stop_at),
            "state": state,
            "active_session": serialize_session(active, self._now()) if active is not None else None,
            "session_required_for_automation": True,
            "broker_connected": bool(conn_info.get("connected")),
            "data_source": conn_info.get("broker") or "none",
            "simulation_mode": bool(preference_config(pref).get("simulation_mode")),
            "market": market,
            "selected_broker": pref.selected_broker,
        }
