"""Dashboard, portfolio, engine controls, sessions, proposals, orders and executions."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.audit import service as audit_service
from backend.brokers import service as broker_service
from backend.config.settings import Settings
from backend.database.db import iso_utc
from backend.database.models import (
    AiAnalysis, Execution, Order, OrderProposal, PortfolioSnapshot, Position, TradingSession, User,
)
from backend.errors import ConflictError, NotFoundError
from backend.execution.engine import TradingEngine, serialize_session
from backend.portfolio.service import (
    account_state, get_preference, open_positions, serialize_analysis, serialize_execution,
    serialize_order, serialize_position, serialize_proposal,
)
from backend.risk.planner import estimate_trade_plan
from backend.risk.service import config_with_derived, preference_config
from .deps import client_ip, get_current_user, get_db, get_engine, get_settings, rate_limit
from .schemas import (
    EmergencyResetRequest, PlanEstimateRequest, RejectProposalRequest, SessionAuthorizeRequest,
)

router = APIRouter(tags=["trading"])


def _session_dict(row: TradingSession, settings: Settings) -> Dict[str, Any]:
    return serialize_session(row, settings.now())


@router.get("/dashboard")
def dashboard(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings),
              user: User = Depends(get_current_user)):
    pref = get_preference(db, user.id)
    state = account_state(db, user.id, settings, pref)
    config = config_with_derived(state.pop("config"))
    engine = TradingEngine(db, user, settings, market_factory=request.app.state.market_factory)
    positions = open_positions(db, user.id)
    proposals = db.scalars(select(OrderProposal).where(OrderProposal.user_id == user.id)
                           .order_by(OrderProposal.id.desc()).limit(30)).all()
    orders = db.scalars(select(Order).where(Order.user_id == user.id)
                        .order_by(Order.id.desc()).limit(40)).all()
    executions = db.scalars(select(Execution).where(Execution.user_id == user.id)
                            .order_by(Execution.id.desc()).limit(40)).all()
    latest = db.scalar(select(AiAnalysis).where(AiAnalysis.user_id == user.id)
                       .order_by(AiAnalysis.id.desc()).limit(1))
    sessions = db.scalars(select(TradingSession).where(TradingSession.user_id == user.id)
                          .order_by(TradingSession.id.desc()).limit(15)).all()
    closed = db.scalars(select(Position).where(Position.user_id == user.id, Position.status == "closed")
                        .order_by(Position.id.desc()).limit(10)).all()
    return {
        "portfolio": state,
        "config": config,
        "mode": pref.mode,
        "config_version": pref.config_version,
        "positions": [serialize_position(p) for p in positions],
        "recent_closed_positions": [serialize_position(p) for p in closed],
        "proposals": [serialize_proposal(p) for p in proposals],
        "orders": [serialize_order(o) for o in orders],
        "executions": [serialize_execution(e) for e in executions],
        "activity": audit_service.recent_activity(db, user.id, 60),
        "latest_analysis": serialize_analysis(latest) if latest else None,
        "engine": engine.engine_status(),
        "sessions": [_session_dict(s, settings) for s in sessions],
        "brokers": broker_service.broker_cards(db, user.id, settings),
        "server_time": iso_utc(settings.now()),
    }


@router.get("/portfolio")
def get_portfolio(request: Request, db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings), user: User = Depends(get_current_user)):
    pref = get_preference(db, user.id)
    state = account_state(db, user.id, settings, pref)
    config = config_with_derived(state.pop("config"))
    positions = open_positions(db, user.id)
    closed = db.scalars(select(Position).where(Position.user_id == user.id, Position.status == "closed")
                        .order_by(Position.id.desc()).limit(100)).all()
    executions = db.scalars(select(Execution).where(Execution.user_id == user.id)
                            .order_by(Execution.id.desc()).limit(150)).all()
    snaps = db.scalars(select(PortfolioSnapshot).where(PortfolioSnapshot.user_id == user.id)
                       .order_by(PortfolioSnapshot.id.desc()).limit(300)).all()
    snaps = list(reversed(snaps))
    return {
        "portfolio": state,
        "config": config,
        "positions": [serialize_position(p) for p in positions],
        "closed_positions": [serialize_position(p) for p in closed],
        "executions": [serialize_execution(e) for e in executions],
        "equity_curve": [{"time": iso_utc(s.captured_at), "equity_inr": s.equity_inr,
                          "net_pnl_inr": s.net_pnl_inr} for s in snaps],
        "mode": pref.mode,
    }


@router.post("/engine/scan")
def engine_scan(request: Request, db: Session = Depends(get_db),
                engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "engine_scan", 12, 60)
    return engine.run_scan()


@router.post("/engine/pause")
def engine_pause(request: Request, db: Session = Depends(get_db),
                 engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "engine_control", 60, 60)
    pref = engine.pause_engine()
    db.flush()
    return {"paused": True, "engine": engine.engine_status()}


@router.post("/engine/resume")
def engine_resume(request: Request, db: Session = Depends(get_db),
                  engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "engine_control", 60, 60)
    pref = engine.resume_engine()
    db.flush()
    return {"paused": False, "engine": engine.engine_status()}


@router.post("/engine/stop")
def engine_stop(request: Request, db: Session = Depends(get_db),
                engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "engine_control", 60, 60)
    result = engine.stop_automation()
    db.flush()
    return {**result, "engine": engine.engine_status()}


@router.post("/engine/emergency-stop")
def engine_emergency_stop(request: Request, db: Session = Depends(get_db),
                          engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "emergency", 20, 60)
    result = engine.emergency_stop(ip=client_ip(request))
    db.flush()
    return {**result, "engine": engine.engine_status()}


@router.post("/engine/reset-emergency-stop")
def engine_reset_emergency(payload: EmergencyResetRequest, request: Request, db: Session = Depends(get_db),
                           engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "emergency", 20, 60)
    result = engine.reset_emergency_stop(payload.confirm, ip=client_ip(request))
    db.flush()
    return {**result, "engine": engine.engine_status()}


@router.post("/engine/monitor")
def engine_monitor(request: Request, db: Session = Depends(get_db),
                   engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "engine_monitor", 60, 60)
    return engine.monitor_positions()


@router.post("/engine/tick")
def engine_tick(request: Request, db: Session = Depends(get_db),
                engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "engine_tick", 30, 60)
    return engine.automation_tick()


@router.post("/plan/estimate")
def plan_estimate(payload: PlanEstimateRequest, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    rate_limit(request, "plan_estimate", 120, 60)
    pref = get_preference(db, user.id)
    config = preference_config(pref)
    return estimate_trade_plan(payload.model_dump(exclude_none=True), config)


@router.get("/engine/status")
def engine_status(request: Request, db: Session = Depends(get_db),
                  engine: TradingEngine = Depends(get_engine)):
    return engine.engine_status()


@router.get("/sessions")
def list_sessions(request: Request, db: Session = Depends(get_db),
                  settings: Settings = Depends(get_settings),
                  user: User = Depends(get_current_user)):
    rows = db.scalars(select(TradingSession).where(TradingSession.user_id == user.id)
                      .order_by(TradingSession.id.desc()).limit(50)).all()
    return {"sessions": [_session_dict(s, settings) for s in rows],
            "note": "Sessions are paper-only, single-session, time-limited and do not auto-renew."}


@router.post("/sessions/authorize")
def authorize_session_route(payload: SessionAuthorizeRequest, request: Request,
                            db: Session = Depends(get_db),
                            engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "session_authorize", 10, 300)
    session = engine.authorize_session(
        typed_yes=payload.typed_yes, broker=payload.broker, duration_minutes=payload.duration_minutes,
        max_capital_inr=payload.max_capital_inr, max_loss_inr=payload.max_loss_inr,
        max_trades_per_day=payload.max_trades_per_day, symbols=payload.symbols, ip=client_ip(request),
    )
    db.flush()
    return {"session": serialize_session(session, engine.settings.now()), "engine": engine.engine_status()}


@router.post("/sessions/{session_id}/revoke")
def revoke_session_route(session_id: int, request: Request, db: Session = Depends(get_db),
                         engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "engine_control", 60, 60)
    row = engine.revoke_session(session_id)
    db.flush()
    return {"session": serialize_session(row, engine.settings.now()), "engine": engine.engine_status()}


@router.get("/proposals")
def list_proposals(request: Request, status: Optional[str] = Query(default=None),
                   limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    stmt = select(OrderProposal).where(OrderProposal.user_id == user.id)
    if status:
        stmt = stmt.where(OrderProposal.status == status)
    rows = db.scalars(stmt.order_by(OrderProposal.id.desc()).limit(limit)).all()
    return {"proposals": [serialize_proposal(p) for p in rows]}


def _owned_proposal(db: Session, user_id: int, proposal_id: int) -> OrderProposal:
    row = db.get(OrderProposal, proposal_id)
    if row is None or row.user_id != user_id:
        raise NotFoundError("Trade proposal not found.", "PROPOSAL_NOT_FOUND")
    return row


@router.post("/proposals/{proposal_id}/approve")
def approve_proposal_route(proposal_id: int, request: Request, db: Session = Depends(get_db),
                           engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "proposal_action", 60, 60)
    _owned_proposal(db, engine.user.id, proposal_id)
    result = engine.approve_proposal(proposal_id, actor=engine.user.name)
    db.flush()
    return result


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal_route(proposal_id: int, request: Request, payload: Optional[RejectProposalRequest] = None,
                          db: Session = Depends(get_db), engine: TradingEngine = Depends(get_engine)):
    rate_limit(request, "proposal_action", 60, 60)
    _owned_proposal(db, engine.user.id, proposal_id)
    result = engine.reject_proposal(proposal_id, actor=engine.user.name)
    db.flush()
    return result


@router.get("/orders")
def list_orders(request: Request, status: Optional[str] = Query(default=None),
                limit: int = Query(default=100, ge=1, le=300), db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    stmt = select(Order).where(Order.user_id == user.id)
    if status:
        stmt = stmt.where(Order.status == status)
    rows = db.scalars(stmt.order_by(Order.id.desc()).limit(limit)).all()
    return {"orders": [serialize_order(o) for o in rows]}


@router.get("/executions")
def list_executions(request: Request, limit: int = Query(default=100, ge=1, le=300),
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(select(Execution).where(Execution.user_id == user.id)
                      .order_by(Execution.id.desc()).limit(limit)).all()
    return {"executions": [serialize_execution(e) for e in rows]}
