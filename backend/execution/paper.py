"""Paper execution simulator with charges, slippage, partial fills and rejections.

Paper fills are simulated. They are not broker fills and never claim to be.
The only broker-connected activities on this platform are read-only account
and market data calls through official APIs.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from trader_core import charges as charges_core
from trader_core.markets import get_profile, round_to_tick

from backend.database.db import to_naive_utc
from backend.database.models import Execution, Order, PaperAccount, Position

PROFILE = get_profile("india")


class PaperReject(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _fill_price(side: str, quote_price: float, slippage_bps: int) -> float:
    factor = 1.0 + (float(slippage_bps) / 10000.0) if side == "BUY" else 1.0 - (float(slippage_bps) / 10000.0)
    price = float(quote_price) * factor
    return round(round_to_tick(PROFILE, price), 2)


def fill_paper_order(db: Session, account: PaperAccount, order: Order, quote_price: float,
                     settings, *, fill_ratio: float = 1.0, now: Optional[Any] = None) -> Dict[str, Any]:
    """Fill all or part of a pending paper order at the quote plus adverse slippage.

    Raises PaperReject for insufficient funds, missing position, bad quantity or
    an invalid quote. The caller turns PaperReject into a rejected order.
    """
    now = to_naive_utc(now or settings.now())
    side = str(order.side).upper()
    if side not in ("BUY", "SELL"):
        raise PaperReject("INVALID_SIDE")
    if order.status not in ("pending", "submitted", "partial"):
        raise PaperReject("ORDER_NOT_OPEN")
    try:
        quote_price = float(quote_price)
    except (TypeError, ValueError):
        raise PaperReject("INVALID_QUOTE")
    if quote_price <= 0:
        raise PaperReject("INVALID_QUOTE")
    if not 0 < float(fill_ratio) <= 1.0:
        raise PaperReject("INVALID_FILL_RATIO")
    remaining = int(order.qty) - int(order.filled_qty or 0)
    if remaining <= 0:
        raise PaperReject("NOTHING_TO_FILL")
    fill_qty = int(round(int(order.qty) * float(fill_ratio))) if order.filled_qty in (0, None) \
        else int(round(remaining * float(fill_ratio)))
    fill_qty = max(1, min(remaining, fill_qty))
    price = _fill_price(side, quote_price, settings.paper_slippage_bps)
    value = round(price * fill_qty, 2)
    ch = charges_core.side_charges(side.lower(), value, "MIS")
    charges = round(float(ch["total_inr"]), 2)

    if side == "BUY":
        required = round(value + charges, 2)
        if required > float(account.cash_inr) + 1e-6:
            raise PaperReject("INSUFFICIENT_FUNDS")
        pos = db.scalar(select(Position).where(
            Position.user_id == order.user_id, Position.symbol == order.symbol,
            Position.status == "open"))
        if pos is None:
            pos = Position(
                user_id=order.user_id, order_id=order.id, symbol=order.symbol, qty=fill_qty,
                avg_entry_price=price, current_price=price, stop_price=order.stop_price,
                target_price=order.target_price, status="open", open_key=order.symbol,
                opened_at=now, charges_estimated_inr=charges,
            )
            db.add(pos)
        else:
            new_qty = int(pos.qty) + fill_qty
            pos.avg_entry_price = round((pos.avg_entry_price * pos.qty + price * fill_qty) / new_qty, 4)
            pos.qty = new_qty
            pos.current_price = price
            pos.charges_estimated_inr = round(float(pos.charges_estimated_inr) + charges, 2)
            pos.updated_at = now
        account.cash_inr = round(float(account.cash_inr) - required, 2)
        account.charges_today_inr = round(float(account.charges_today_inr) + charges, 2)
        account.charges_cumulative_inr = round(float(account.charges_cumulative_inr) + charges, 2)
        realized_gross = 0.0
    else:
        pos = db.scalar(select(Position).where(
            Position.user_id == order.user_id, Position.symbol == order.symbol,
            Position.status == "open"))
        if pos is None:
            raise PaperReject("NO_OPEN_POSITION")
        if fill_qty > int(pos.qty):
            raise PaperReject("EXIT_EXCEEDS_POSITION")
        proceeds = round(value - charges, 2)
        realized_gross = round((price - float(pos.avg_entry_price)) * fill_qty, 2)
        account.cash_inr = round(float(account.cash_inr) + proceeds, 2)
        account.charges_today_inr = round(float(account.charges_today_inr) + charges, 2)
        account.charges_cumulative_inr = round(float(account.charges_cumulative_inr) + charges, 2)
        account.realized_gross_today_inr = round(float(account.realized_gross_today_inr) + realized_gross, 2)
        account.realized_gross_cumulative_inr = round(
            float(account.realized_gross_cumulative_inr) + realized_gross, 2)
        pos.qty = int(pos.qty) - fill_qty
        pos.realized_gross_pnl_inr = round(float(pos.realized_gross_pnl_inr) + realized_gross, 2)
        pos.charges_estimated_inr = round(float(pos.charges_estimated_inr) + charges, 2)
        pos.current_price = price
        pos.updated_at = now
        if pos.qty == 0:
            pos.status = "closed"
            pos.open_key = None
            pos.closed_at = now
            pos.exit_reason = order.exit_reason or order.reason or "MANUAL_EXIT"

    order.filled_qty = int(order.filled_qty or 0) + fill_qty
    order.avg_fill_price = price
    order.charges_estimated_inr = round(float(order.charges_estimated_inr or 0.0) + charges, 2)
    order.status = "filled" if order.filled_qty >= int(order.qty) else "partial"
    order.filled_at = now if order.status == "filled" else order.filled_at
    order.updated_at = now
    account.updated_at = now

    ex = Execution(
        user_id=order.user_id, order_id=order.id,
        broker_trade_id="PAPER-" + uuid.uuid4().hex[:16].upper(),
        qty=fill_qty, price=price, value_inr=value, realized_gross_inr=realized_gross,
        charges_estimated_inr=charges, charges_actual_inr=None, source="paper_simulator",
        verified=True, executed_at=now,
    )
    db.add(ex)
    db.flush()

    # Keep the paper account's peak mark updated.
    open_rows = db.scalars(select(Position).where(
        Position.user_id == order.user_id, Position.status == "open")).all()
    mv = sum(float(p.current_price or p.avg_entry_price) * int(p.qty) for p in open_rows)
    equity = round(float(account.cash_inr) + mv, 2)
    if equity > float(account.peak_equity_inr):
        account.peak_equity_inr = equity

    return {
        "order": order, "execution": ex, "position": pos, "fill_qty": fill_qty,
        "fill_price": price, "value_inr": value, "charges_inr": charges,
        "realized_gross_inr": realized_gross, "source": "paper_simulator",
        "verified": True, "paper": True,
    }


def cancel_open_paper_orders(db: Session, user_id: int, reason: str, now: Optional[Any] = None) -> int:
    rows = db.scalars(select(Order).where(
        Order.user_id == user_id, Order.mode == "paper",
        Order.status.in_(("pending", "submitted", "partial")))).all()
    count = 0
    for order in rows:
        order.status = "cancelled"
        order.error = reason
        order.updated_at = now or to_naive_utc(None)
        count += 1
    return count
