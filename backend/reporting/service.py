"""Daily trading report from persisted executions, orders, positions and AI records."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.audit import service as audit_service
from backend.config.settings import Settings
from backend.database.db import iso_utc, to_naive_utc, utcnow
from backend.database.models import (
    ActivityEvent, AiAnalysis, DailyReport, Execution, Order, OrderProposal, PortfolioSnapshot,
    Position, User,
)
from backend.portfolio import service as portfolio
from backend.portfolio.service import account_state, get_preference, serialize_position
from backend.risk import service as risk

IST = ZoneInfo("Asia/Kolkata")


def _day_range_utc(day_str: str):
    day = date.fromisoformat(day_str)
    start_local = datetime.combine(day, time(0, 0), tzinfo=IST)
    end_local = start_local + timedelta(days=1)
    return to_naive_utc(start_local), to_naive_utc(end_local)


def _sum(rows: List[Any], attr: str) -> float:
    return round(sum(float(getattr(r, attr) or 0.0) for r in rows), 2)


def generate_daily_report(db: Session, user: User, settings: Settings,
                          report_date: Optional[str] = None) -> Dict[str, Any]:
    pref = get_preference(db, user.id)
    today = settings.now().astimezone(IST).date().isoformat()
    day = report_date or today
    try:
        day_obj = date.fromisoformat(day)
    except ValueError:
        raise ValueError("report_date must be YYYY-MM-DD")
    if day_obj > date.fromisoformat(today):
        raise ValueError("Cannot generate a report for a future date")
    start, end = _day_range_utc(day)
    state = account_state(db, user.id, settings, pref)
    account = portfolio.get_or_create_account(db, user.id, settings, pref)

    execs = list(db.scalars(select(Execution).where(
        Execution.user_id == user.id, Execution.executed_at >= start,
        Execution.executed_at < end).order_by(Execution.id.asc())).all())
    order_rows = list(db.scalars(select(Order).where(
        Order.user_id == user.id, Order.created_at >= start, Order.created_at < end)).all())
    order_by_id = {o.id: o for o in order_rows}
    # Some fills can refer to orders created before midnight (rare in intraday). Load them too.
    missing_ids = [e.order_id for e in execs if e.order_id not in order_by_id]
    if missing_ids:
        for o in db.scalars(select(Order).where(Order.id.in_(missing_ids))).all():
            order_by_id[o.id] = o

    buy_execs = [e for e in execs if order_by_id.get(e.order_id) and order_by_id[e.order_id].side == "BUY"]
    sell_execs = [e for e in execs if order_by_id.get(e.order_id) and order_by_id[e.order_id].side == "SELL"]
    buy_value = _sum(buy_execs, "value_inr")
    sell_value = _sum(sell_execs, "value_inr")
    realized_gross = _sum(sell_execs, "realized_gross_inr")
    estimated_charges = _sum(execs, "charges_estimated_inr")
    actual_rows = [e for e in execs if e.charges_actual_inr is not None]
    actual_available = len(execs) > 0 and len(actual_rows) == len(execs)
    actual_charges = _sum(actual_rows, "charges_actual_inr") if actual_rows else 0.0
    charges_used = actual_charges if actual_available else estimated_charges
    paper_sources = sorted(set(e.source for e in execs))

    closed_today = list(db.scalars(select(Position).where(
        Position.user_id == user.id, Position.status == "closed",
        Position.closed_at >= start, Position.closed_at < end)).all())
    successful = 0
    losing = 0
    for pos in closed_today:
        net = float(pos.realized_gross_pnl_inr or 0.0) - float(pos.charges_estimated_inr or 0.0)
        if net > 0:
            successful += 1
        elif net < 0:
            losing += 1

    open_pos = list(db.scalars(select(Position).where(
        Position.user_id == user.id, Position.status == "open")).all())
    if day == today:
        starting_equity = float(account.day_start_equity_inr)
        ending_equity = float(state["equity_inr"])
        unrealized = float(state["unrealized_pnl_inr"])
        basis = "paper_account_day_start"
    else:
        snaps = list(db.scalars(select(PortfolioSnapshot).where(
            PortfolioSnapshot.user_id == user.id, PortfolioSnapshot.captured_at >= start,
            PortfolioSnapshot.captured_at < end).order_by(PortfolioSnapshot.id.asc())).all())
        starting_equity = float(snaps[0].starting_equity_inr) if snaps else float(account.starting_cash_inr)
        ending_equity = float(snaps[-1].equity_inr) if snaps else round(starting_equity + realized_gross - charges_used, 2)
        unrealized = float(snaps[-1].unrealized_inr) if snaps else 0.0
        basis = "portfolio_snapshots" if snaps else "fallback"

    net_pnl = round(realized_gross - charges_used + unrealized, 2)
    daily_return_pct = round(100.0 * net_pnl / starting_equity, 4) if starting_equity else 0.0

    snaps = list(db.scalars(select(PortfolioSnapshot).where(
        PortfolioSnapshot.user_id == user.id, PortfolioSnapshot.captured_at >= start,
        PortfolioSnapshot.captured_at < end).order_by(PortfolioSnapshot.id.asc())).all())
    peak = starting_equity
    max_dd = 0.0
    for snap in snaps:
        peak = max(peak, float(snap.equity_inr))
        if peak > 0:
            max_dd = max(max_dd, 100.0 * (peak - float(snap.equity_inr)) / peak)
    peak = max(peak, ending_equity)
    if peak > 0:
        max_dd = max(max_dd, 100.0 * (peak - ending_equity) / peak)

    filled_today = [o for o in order_by_id.values() if o.status in ("filled", "partial")]
    stop_loss_events = sum(1 for o in filled_today if o.side == "SELL" and o.exit_reason == "STOP_LOSS")
    take_profit_events = sum(1 for o in filled_today if o.side == "SELL" and o.exit_reason == "TAKE_PROFIT")
    rejected_orders = sum(1 for o in order_rows if o.status == "rejected")
    unverified_orders = [o for o in order_rows if o.status == "unverified"]
    unverified_executions = [e for e in execs if not e.verified]

    analyses_today = list(db.scalars(select(AiAnalysis).where(
        AiAnalysis.user_id == user.id, AiAnalysis.created_at >= start,
        AiAnalysis.created_at < end).order_by(AiAnalysis.id.desc())).all())
    activity_today = list(db.scalars(select(ActivityEvent).where(
        ActivityEvent.user_id == user.id, ActivityEvent.created_at >= start,
        ActivityEvent.created_at < end)).all())
    activity_counts: Dict[str, int] = {}
    for ev in activity_today:
        activity_counts[ev.kind] = activity_counts.get(ev.kind, 0) + 1
    latest_analysis = analyses_today[0] if analyses_today else None
    proposals_today = list(db.scalars(select(OrderProposal).where(
        OrderProposal.user_id == user.id, OrderProposal.created_at >= start,
        OrderProposal.created_at < end)).all())

    cfg = state["config"]
    report: Dict[str, Any] = {
        "report_type": "webapp_daily_report",
        "date": day,
        "timezone": "Asia/Kolkata",
        "currency": "INR",
        "market": "india",
        "mode": "PAPER",
        "broker": pref.selected_broker or state["config"]["market"],
        "data_source": (
            "paper simulator with simulated market data"
            if risk.preference_config(pref).get("simulation_mode")
            else "paper simulator with broker market data"
        ),
        "generated_at": iso_utc(to_naive_utc(settings.now())),
        "starting_equity_basis": basis,
        "starting_equity_inr": round(starting_equity, 2),
        "ending_equity_inr": round(ending_equity, 2),
        "total_trades": len(closed_today),
        "successful_trades": successful,
        "losing_trades": losing,
        "open_positions_count": len(open_pos),
        "open_positions": [serialize_position(p) for p in open_pos],
        "exit_executions": len(sell_execs),
        "buy_executions": len(buy_execs),
        "buy_value_inr": buy_value,
        "sell_value_inr": sell_value,
        "realized_gross_pnl_inr": realized_gross,
        "unrealized_pnl_inr": round(unrealized, 2),
        "estimated_charges_inr": estimated_charges,
        "actual_charges_inr": actual_charges if actual_available else None,
        "charges_actual_available": actual_available,
        "charges_used_in_net_inr": charges_used,
        "charges_source": (
            "no_executions" if not execs else
            "actual_broker_charges" if actual_available else
            "estimated_paper_simulator" if paper_sources == ["paper_simulator"] else "estimated"
        ),
        "net_pnl_inr": net_pnl,
        "realized_net_pnl_inr": round(realized_gross - charges_used, 2),
        "daily_return_pct": daily_return_pct,
        "daily_drawdown_pct": round(max_dd, 4),
        "stop_loss_events": stop_loss_events,
        "take_profit_events": take_profit_events,
        "rejected_orders": rejected_orders,
        "unverified_orders": len(unverified_orders),
        "unverified_executions": len(unverified_executions),
        "exits_total": len(sell_execs),
        "ai_decision_summary": {
            "analyses_run": len(analyses_today),
            "latest_analysis_id": latest_analysis.id if latest_analysis else None,
            "latest_summary": latest_analysis.summary if latest_analysis else "No AI analysis was run today.",
            "proposals_created": len(proposals_today),
            "proposals_approved": sum(1 for p in proposals_today if p.status in ("executed", "partially_executed", "approved")),
            "proposals_rejected": sum(1 for p in proposals_today if p.status == "rejected"),
            "proposals_blocked": sum(1 for p in proposals_today if p.status in ("blocked", "expired")),
            "risk_failures": activity_counts.get("risk_failed", 0),
            "stop_loss_alerts": activity_counts.get("stop_loss_triggered", 0),
            "take_profit_alerts": activity_counts.get("take_profit_reached", 0),
            "strategy": cfg.get("trading_style"),
            "note": "Decisions come from deterministic rules on broker data and backend risk checks.",
        },
        "risk_limits": {
            "max_capital_inr": cfg["max_capital_inr"], "max_per_slot_inr": cfg["max_per_slot_inr"],
            "daily_loss_limit_inr": cfg["daily_loss_limit_inr"],
            "kill_switch_equity_inr": cfg["kill_switch_equity_inr"],
            "stop_loss_pct": cfg["stop_loss_pct"], "take_profit_pct": cfg["take_profit_pct"],
            "max_slots": cfg["max_slots"],
        },
        "risk_state": {
            "kill_switch_active": bool(state["kill_switch_active"]),
            "daily_loss_breached": bool(state["daily_loss_breached"]),
            "daily_loss_used_inr": state["daily_loss_used_inr"],
            "drawdown_pct": state["drawdown_pct"],
            "emergency_stop": bool(pref.emergency_stop),
        },
        "executions": [portfolio.serialize_execution(e) for e in execs],
        "disclaimer": (
            "Not financial advice. Paper fills and estimated charges are simulated, not broker fills. "
            "Live order submission is disabled. Realized P&L is separated from unrealized P&L."
        ),
    }

    existing = db.scalar(select(DailyReport).where(
        DailyReport.user_id == user.id, DailyReport.report_date == day))
    if existing is None:
        existing = DailyReport(user_id=user.id, report_date=day, net_pnl_inr=net_pnl,
                               payload_json=report, created_at=to_naive_utc(settings.now()),
                               updated_at=to_naive_utc(settings.now()))
        db.add(existing)
    else:
        existing.net_pnl_inr = net_pnl
        existing.payload_json = report
        existing.updated_at = to_naive_utc(settings.now())
    db.flush()
    audit_service.audit(db, user.id, "daily_report.generated", "daily_report", day,
                        {"net_pnl_inr": net_pnl, "trades": len(closed_today)})
    if not (activity_counts.get("daily_report_generated") and report_date is None):
        audit_service.activity(db, user.id, "daily_report_generated",
                               "Daily report generated for %s. Net paper P&L INR %.2f." % (day, net_pnl),
                               "info", {"date": day, "net_pnl_inr": net_pnl})
    return report


def list_reports(db: Session, user_id: int, limit: int = 30) -> List[Dict[str, Any]]:
    rows = db.scalars(select(DailyReport).where(DailyReport.user_id == user_id)
                      .order_by(DailyReport.report_date.desc()).limit(min(limit, 100))).all()
    out = []
    for row in rows:
        payload = row.payload_json or {}
        out.append({
            "date": row.report_date, "net_pnl_inr": row.net_pnl_inr,
            "ending_equity_inr": payload.get("ending_equity_inr"),
            "total_trades": payload.get("total_trades", 0),
            "charges_source": payload.get("charges_source"),
            "generated_at": iso_utc(row.updated_at), "report": payload,
        })
    return out


def get_report(db: Session, user_id: int, day: str) -> Optional[Dict[str, Any]]:
    row = db.scalar(select(DailyReport).where(
        DailyReport.user_id == user_id, DailyReport.report_date == day))
    if row is None:
        return None
    out = dict(row.payload_json or {})
    out["stored_at"] = iso_utc(row.updated_at)
    return out
