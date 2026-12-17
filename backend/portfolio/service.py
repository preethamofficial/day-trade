"""Portfolio state, paper account rollover and serializers."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.audit import service as audit_service
from backend.config.settings import Settings
from backend.database.db import iso_utc, to_naive_utc, utcnow
from backend.database.models import (
    AiAnalysis, Execution, Order, OrderProposal, PaperAccount, PortfolioSnapshot, Position,
    TradingPreference,
)
from backend.risk.service import DEFAULT_USER_CONFIG, config_with_derived, preference_config

IST = ZoneInfo("Asia/Kolkata")


def ist_today(settings: Settings) -> str:
    return settings.now().astimezone(IST).date().isoformat()


def get_preference(db: Session, user_id: int) -> TradingPreference:
    pref = db.scalar(select(TradingPreference).where(TradingPreference.user_id == user_id))
    if pref is None:
        pref = TradingPreference(
            user_id=user_id, mode="analysis", selected_broker=None, paper=True,
            config_json=dict(DEFAULT_USER_CONFIG), config_version=1, engine_paused=False,
            emergency_stop=False,
        )
        db.add(pref)
        db.flush()
    return pref


def open_positions(db: Session, user_id: int) -> List[Position]:
    return list(db.scalars(select(Position).where(
        Position.user_id == user_id, Position.status == "open").order_by(Position.id.asc())).all())


def _market_value(pos: Position) -> float:
    price = float(pos.current_price if pos.current_price is not None else pos.avg_entry_price)
    return price * int(pos.qty)


def current_equity(account: PaperAccount, positions: List[Position]) -> float:
    return float(account.cash_inr) + sum(_market_value(p) for p in positions)


def get_or_create_account(db: Session, user_id: int, settings: Settings,
                          pref: Optional[TradingPreference] = None) -> PaperAccount:
    pref = pref or get_preference(db, user_id)
    account = db.scalar(select(PaperAccount).where(PaperAccount.user_id == user_id))
    config = preference_config(pref)
    capital = round(float(config["max_capital_inr"]), 2)
    today = ist_today(settings)
    if account is None:
        account = PaperAccount(
            user_id=user_id, starting_cash_inr=capital, cash_inr=capital, day=today,
            day_start_equity_inr=capital, peak_equity_inr=capital,
            realized_gross_today_inr=0.0, charges_today_inr=0.0,
            realized_gross_cumulative_inr=0.0, charges_cumulative_inr=0.0,
        )
        db.add(account)
        db.flush()
    return account


def roll_paper_day(db: Session, account: PaperAccount, settings: Settings) -> bool:
    today = ist_today(settings)
    if account.day == today:
        return False
    positions = open_positions(db, account.user_id)
    equity = round(current_equity(account, positions), 2)
    account.day = today
    account.day_start_equity_inr = equity
    account.peak_equity_inr = max(equity, float(account.starting_cash_inr))
    account.realized_gross_today_inr = 0.0
    account.charges_today_inr = 0.0
    account.updated_at = utcnow()
    return True


def account_state(db: Session, user_id: int, settings: Settings,
                  pref: Optional[TradingPreference] = None, roll: bool = True) -> Dict[str, Any]:
    pref = pref or get_preference(db, user_id)
    account = get_or_create_account(db, user_id, settings, pref)
    if roll:
        roll_paper_day(db, account, settings)
    positions = open_positions(db, user_id)
    config = preference_config(pref)
    invested = 0.0
    market_value = 0.0
    unrealized = 0.0
    pos_map: Dict[str, Dict[str, Any]] = {}
    for pos in positions:
        price = float(pos.current_price if pos.current_price is not None else pos.avg_entry_price)
        inv = price * 0.0 + pos.avg_entry_price * pos.qty
        mv = price * pos.qty
        upnl = (price - pos.avg_entry_price) * pos.qty
        invested += inv
        market_value += mv
        unrealized += upnl
        pos_map[pos.symbol] = {
            "id": pos.id, "symbol": pos.symbol, "qty": int(pos.qty),
            "avg_entry_price": float(pos.avg_entry_price), "current_price": price,
            "stop_price": pos.stop_price, "target_price": pos.target_price,
            "opened_at": iso_utc(pos.opened_at),
        }
    cash = round(float(account.cash_inr), 2)
    equity = round(cash + market_value, 2)
    if equity > float(account.peak_equity_inr):
        account.peak_equity_inr = equity
    day_start = float(account.day_start_equity_inr)
    realized_gross = round(float(account.realized_gross_today_inr), 2)
    charges_today = round(float(account.charges_today_inr), 2)
    realized_net = round(realized_gross - charges_today, 2)
    unrealized = round(unrealized, 2)
    net_pnl = round(realized_net + unrealized, 2)
    daily_return = round(100.0 * net_pnl / day_start, 4) if day_start else 0.0
    peak = max(float(account.peak_equity_inr), day_start, equity)
    drawdown = round(max(0.0, 100.0 * (peak - equity) / peak), 4) if peak > 0 else 0.0
    kill = float(config["kill_switch_equity_inr"])
    daily_limit = float(config["daily_loss_limit_inr"])
    kill_active = equity < kill - 1e-9
    daily_loss_breached = net_pnl <= -daily_limit + 1e-9
    return {
        "day": account.day,
        "currency": "INR",
        "total_capital_inr": round(float(account.starting_cash_inr), 2),
        "starting_equity_inr": round(day_start, 2),
        "available_balance_inr": cash,
        "available_cash_inr": cash,
        "cash_inr": cash,
        "invested_inr": round(invested, 2),
        "current_portfolio_value_inr": round(market_value, 2),
        "equity_inr": equity,
        "realized_gross_today_inr": realized_gross,
        "realized_net_today_inr": realized_net,
        "unrealized_pnl_inr": unrealized,
        "net_pnl_inr": net_pnl,
        "charges_today_inr": charges_today,
        "daily_return_pct": daily_return,
        "drawdown_pct": drawdown,
        "peak_equity_inr": round(peak, 2),
        "daily_loss_limit_inr": daily_limit,
        "daily_loss_used_inr": round(max(0.0, -min(net_pnl, 0.0)), 2),
        "daily_loss_breached": daily_loss_breached,
        "kill_switch_equity_inr": kill,
        "kill_switch_active": kill_active,
        "new_entries_allowed": not (kill_active or daily_loss_breached or pref.emergency_stop),
        "slots_used": len(positions),
        "max_slots": int(config["max_slots"]),
        "open_positions_map": pos_map,
        "open_positions_count": len(positions),
        "exposure_inr": round(invested, 2),
        "max_exposure_inr": float(config["max_exposure_inr"]),
        "config": config_with_derived(config),
    }


def create_snapshot(db: Session, user_id: int, state: Dict[str, Any]) -> PortfolioSnapshot:
    snap = PortfolioSnapshot(
        user_id=user_id, captured_at=to_naive_utc(None) or utcnow(),
        starting_equity_inr=state["starting_equity_inr"], cash_inr=state["available_balance_inr"],
        invested_inr=state["invested_inr"], market_value_inr=state["current_portfolio_value_inr"],
        equity_inr=state["equity_inr"], realized_gross_inr=state["realized_gross_today_inr"],
        unrealized_inr=state["unrealized_pnl_inr"], charges_inr=state["charges_today_inr"],
        net_pnl_inr=state["net_pnl_inr"], daily_return_pct=state["daily_return_pct"],
        drawdown_pct=state["drawdown_pct"],
    )
    db.add(snap)
    return snap


def serialize_position(pos: Position) -> Dict[str, Any]:
    current = float(pos.current_price if pos.current_price is not None else pos.avg_entry_price)
    pnl = round((current - float(pos.avg_entry_price)) * int(pos.qty), 2) if pos.status == "open" \
        else round(float(pos.realized_gross_pnl_inr), 2)
    return {
        "id": pos.id,
        "symbol": pos.symbol,
        "quantity": int(pos.qty),
        "avg_entry_price": round(float(pos.avg_entry_price), 2),
        "current_price": round(current, 2),
        "investment_value": round(float(pos.avg_entry_price) * int(pos.qty), 2),
        "current_value": round(current * int(pos.qty), 2),
        "pnl_inr": pnl,
        "pnl_pct": round(100.0 * pnl / (float(pos.avg_entry_price) * int(pos.qty)), 2)
        if pos.avg_entry_price and pos.qty else 0.0,
        "stop_loss": round(float(pos.stop_price), 2) if pos.stop_price is not None else None,
        "take_profit": round(float(pos.target_price), 2) if pos.target_price is not None else None,
        "status": pos.status,
        "exit_reason": pos.exit_reason,
        "opened_at": iso_utc(pos.opened_at),
        "closed_at": iso_utc(pos.closed_at),
    }


def serialize_order(order: Order) -> Dict[str, Any]:
    return {
        "id": order.id,
        "order_ref": order.order_ref,
        "broker_order_id": order.broker_order_id,
        "broker": order.broker,
        "mode": order.mode,
        "symbol": order.symbol,
        "side": order.side,
        "order_type": order.order_type,
        "qty": order.qty,
        "price": order.price,
        "stop_price": order.stop_price,
        "target_price": order.target_price,
        "status": order.status,
        "filled_qty": order.filled_qty,
        "avg_fill_price": order.avg_fill_price,
        "charges_estimated_inr": order.charges_estimated_inr,
        "charges_actual_inr": order.charges_actual_inr,
        "exit_reason": order.exit_reason,
        "reason": order.reason,
        "error": order.error,
        "created_at": iso_utc(order.created_at),
        "submitted_at": iso_utc(order.submitted_at),
        "filled_at": iso_utc(order.filled_at),
        "updated_at": iso_utc(order.updated_at),
    }


def serialize_execution(ex: Execution) -> Dict[str, Any]:
    return {
        "id": ex.id,
        "order_id": ex.order_id,
        "broker_trade_id": ex.broker_trade_id,
        "qty": ex.qty,
        "price": ex.price,
        "value_inr": ex.value_inr,
        "charges_estimated_inr": ex.charges_estimated_inr,
        "charges_actual_inr": ex.charges_actual_inr,
        "charges_source": "broker_confirmed" if ex.charges_actual_inr is not None else "estimated",
        "source": ex.source,
        "verified": ex.verified,
        "executed_at": iso_utc(ex.executed_at),
    }


def serialize_proposal(p: OrderProposal) -> Dict[str, Any]:
    return {
        "id": p.id,
        "analysis_id": p.analysis_id,
        "symbol": p.symbol,
        "side": p.side,
        "qty": p.qty,
        "price": p.price,
        "stop_price": p.stop_price,
        "target_price": p.target_price,
        "estimated_charges_inr": p.estimated_charges_inr,
        "risk_reward": p.risk_reward,
        "status": p.status,
        "mode": p.mode,
        "reason": p.reason,
        "exit_reason": p.exit_reason,
        "explanation": p.explanation_json or {},
        "created_at": iso_utc(p.created_at),
        "decided_at": iso_utc(p.decided_at),
        "decided_by": p.decided_by,
    }


def serialize_analysis(a: AiAnalysis) -> Dict[str, Any]:
    return {
        "id": a.id,
        "created_at": iso_utc(a.created_at),
        "mode": a.mode,
        "status": a.status,
        "data_source": a.data_source,
        "data_as_of": iso_utc(a.data_as_of),
        "data_fresh": a.data_fresh,
        "market_open": a.market_open,
        "summary": a.summary,
        "candidates_total": a.candidates_total,
        "eligible_count": a.eligible_count,
        "payload": a.payload_json or {},
    }
