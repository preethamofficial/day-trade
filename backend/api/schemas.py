"""Request schemas with strict validation and no secret echo."""

from __future__ import annotations

from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=10, max_length=256)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=80)


class GrowwConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access_token: str = Field(min_length=8, max_length=4096)


class BrokerSelectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    broker: str = Field(min_length=2, max_length=32)


class ConfigUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    market: Optional[str] = None
    currency: Optional[str] = None
    trading_style: Optional[str] = None
    max_capital_inr: Optional[float] = None
    max_slots: Optional[int] = None
    max_per_slot_inr: Optional[float] = None
    max_trades_per_day: Optional[int] = None
    max_orders_per_day: Optional[int] = None
    trading_start: Optional[str] = None
    trading_end: Optional[str] = None
    no_new_entries_after: Optional[str] = None
    stop_loss_pct: Optional[float] = None
    take_profit_pct: Optional[float] = None
    daily_loss_limit_inr: Optional[float] = None
    max_drawdown_pct: Optional[float] = None
    max_exposure_inr: Optional[float] = None
    max_holding_minutes: Optional[int] = None
    min_reward_risk: Optional[float] = None
    allow_leverage: Optional[bool] = None
    allow_fno: Optional[bool] = None
    allow_short: Optional[bool] = None
    allow_options: Optional[bool] = None
    allow_margin: Optional[bool] = None
    forced_trades: Optional[bool] = None
    simulation_mode: Optional[bool] = None
    mode: Optional[str] = None
    selected_broker: Optional[str] = None


class SessionAuthorizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    typed_yes: str = Field(min_length=1, max_length=32)
    broker: str = Field(min_length=2, max_length=32)
    duration_minutes: int = Field(default=30, ge=5, le=240)
    max_capital_inr: Optional[float] = Field(default=None, gt=0, le=5000)
    max_loss_inr: Optional[float] = Field(default=None, gt=0, le=1000)
    max_trades_per_day: Optional[int] = Field(default=None, ge=1, le=20)
    symbols: List[str] = Field(default_factory=list, max_length=20)


class EmergencyResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: str = Field(min_length=1, max_length=32)


class ReportGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class RejectProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: Optional[str] = Field(default=None, max_length=300)


class PlanEstimateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trades_per_day: Optional[int] = None
    per_trade_inr: Optional[float] = None
    stop_loss_pct: Optional[float] = None
    take_profit_pct: Optional[float] = None
    win_rate_pct: Optional[float] = None
    slippage_bps: Optional[float] = None
    daily_loss_limit_inr: Optional[float] = None
