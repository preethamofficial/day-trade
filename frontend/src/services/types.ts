export interface User {
  id: number;
  email: string;
  name: string;
  created_at: string;
}

export interface ApiErrorPayload {
  code: string;
  message: string;
  details?: Record<string, unknown>;
}

export interface HardLimit {
  min?: number;
  max?: number;
  step?: number;
  [key: string]: unknown;
}

export interface Config {
  market: string;
  currency: string;
  trading_style: string;
  max_capital_inr: number;
  max_slots: number;
  max_per_slot_inr: number;
  max_trades_per_day: number;
  max_orders_per_day: number;
  trading_start: string;
  trading_end: string;
  no_new_entries_after: string;
  stop_loss_pct: number;
  take_profit_pct: number;
  daily_loss_limit_inr: number;
  max_drawdown_pct: number;
  max_exposure_inr: number;
  max_holding_minutes: number;
  min_reward_risk: number;
  allow_leverage: boolean;
  allow_fno: boolean;
  allow_short: boolean;
  allow_options: boolean;
  allow_margin: boolean;
  forced_trades: boolean;
  simulation_mode: boolean;
  kill_switch_equity_inr: number;
}

export interface ConfigPayload {
  config: Config;
  mode: TradingMode;
  selected_broker: string | null;
  paper: boolean;
  config_version: number;
  updated_at: string;
  hard_limits: Record<string, HardLimit>;
  supported_modes: TradingMode[];
  supported_styles: string[];
  supported_markets: string[];
  live_execution_enabled: boolean;
  note: string;
  changed?: boolean;
  changes?: string[];
}

export type TradingMode = "analysis" | "approval" | "automation";

export interface BrokerCard {
  key: string;
  name: string;
  supported?: boolean;
  auth_flow?: string;
  docs_url?: string;
  order_api_documented?: boolean;
  status?: string;
  connected?: boolean;
  account_ref?: string | null;
  display_name?: string | null;
  account_verified?: boolean;
  last_sync_at?: string | null;
  last_verified_at?: string | null;
  token_issued_at?: string | null;
  token_expires_at?: string | null;
  last_error?: string | null;
  live_execution_enabled?: boolean;
  api_status?: Record<string, unknown>;
  token_page?: string;
  token_expiry_note?: string;
  static_ip_required?: boolean;
  static_ip_registered?: boolean;
  configured?: boolean;
  setup_note?: string;
  [key: string]: unknown;
}

export interface BrokersResponse {
  brokers: BrokerCard[];
  selected_broker: string | null;
  live_execution_enabled: boolean;
  live_status_note: string;
}

export interface PortfolioAccount {
  day: string;
  currency: string;
  total_capital_inr: number;
  starting_equity_inr: number;
  available_balance_inr: number;
  available_cash_inr: number;
  cash_inr: number;
  invested_inr: number;
  current_portfolio_value_inr: number;
  equity_inr: number;
  realized_gross_today_inr: number;
  realized_net_today_inr: number;
  unrealized_pnl_inr: number;
  net_pnl_inr: number;
  charges_today_inr: number;
  daily_return_pct: number;
  drawdown_pct: number;
  peak_equity_inr: number;
  daily_loss_limit_inr: number;
  daily_loss_used_inr: number;
  daily_loss_breached: boolean;
  kill_switch_equity_inr: number;
  kill_switch_active: boolean;
  new_entries_allowed: boolean;
  slots_used: number;
  max_slots: number;
  open_positions_count: number;
  exposure_inr: number;
  max_exposure_inr: number;
  config: Config;
  open_positions_map: Record<string, unknown>;
}

export interface Position {
  id: number;
  symbol: string;
  quantity: number;
  avg_entry_price: number;
  current_price: number;
  investment_value: number;
  current_value: number;
  pnl_inr: number;
  pnl_pct: number;
  stop_loss: number | null;
  take_profit: number | null;
  status: string;
  exit_reason: string | null;
  opened_at: string;
  closed_at: string | null;
}

export interface Order {
  id: number;
  order_ref: string;
  broker_order_id: string | null;
  broker: string;
  mode: string;
  symbol: string;
  side: string;
  order_type: string;
  qty: number;
  price: number | null;
  stop_price: number | null;
  target_price: number | null;
  status: string;
  filled_qty: number;
  avg_fill_price: number | null;
  charges_estimated_inr: number;
  charges_actual_inr: number | null;
  exit_reason: string | null;
  reason: string | null;
  error: string | null;
  created_at: string;
  submitted_at: string | null;
  filled_at: string | null;
  updated_at: string;
}

export interface Execution {
  id: number;
  order_id: number;
  broker_trade_id: string | null;
  qty: number;
  price: number;
  value_inr: number;
  charges_estimated_inr: number;
  charges_actual_inr: number | null;
  charges_source: string;
  source: string;
  verified: boolean;
  executed_at: string;
}

export interface Explanation {
  reasons?: string[];
  indicators?: Record<string, unknown>;
  score?: number | null;
  rank?: number | null;
  strategy?: string;
  exit_reason?: string;
  [key: string]: unknown;
}

export interface Proposal {
  id: number;
  analysis_id: number | null;
  symbol: string;
  side: string;
  qty: number;
  price: number;
  stop_price: number | null;
  target_price: number | null;
  estimated_charges_inr: number;
  risk_reward: number | null;
  status: string;
  mode: string;
  reason: string | null;
  exit_reason: string | null;
  explanation: Explanation;
  created_at: string;
  decided_at: string | null;
  decided_by: string | null;
}

export interface Opportunity {
  symbol: string;
  name: string;
  sector: string;
  score: number;
  rank: number;
  signal: string;
  status: string;
  allowed: boolean;
  reasons: string[];
  blocking_reasons: string[];
  blocking_explanation: string[];
  indicators: Record<string, number | string | null>;
  proposed: {
    side: string;
    entry_price: number;
    stop_loss: number;
    take_profit: number;
    qty: number;
    position_value_inr: number;
    total_outlay_inr: number;
    estimated_charges_inr: number;
    risk_reward: number;
    planned_max_loss_inr: number;
    effective_stop_loss_pct: number;
    [key: string]: unknown;
  };
  selected_for_proposal: boolean;
}

export interface RejectedCandidate {
  symbol: string;
  name: string;
  reasons: string[];
  explanation: string[];
  close?: number | null;
  rsi14?: number | null;
  volume_ratio?: number | null;
}

export interface AnalysisPayload {
  source: string;
  data_as_of: string | null;
  data_fresh: boolean;
  market_open: boolean;
  tradable: boolean;
  global_blocks: string[];
  global_block_explanation: string[];
  candidates_total: number;
  fetched: number;
  fetch_errors: number;
  signal_candidates: number;
  eligible_count: number;
  rejected_count: number;
  opportunities: Opportunity[];
  rejected: RejectedCandidate[];
  summary: string;
  strategy: string;
  strategy_note: string;
}

export interface Analysis {
  id: number;
  created_at: string;
  mode: TradingMode;
  status: string;
  data_source: string | null;
  data_as_of: string | null;
  data_fresh: boolean;
  market_open: boolean;
  summary: string | null;
  candidates_total: number;
  eligible_count: number;
  payload: AnalysisPayload;
}

export interface TradingSession {
  id: number;
  broker: string;
  mode: string;
  paper: boolean;
  status: string;
  authorized_by: string;
  authorized_at: string;
  expires_at: string;
  stopped_at: string | null;
  stop_reason: string | null;
  live_execution_enabled: boolean;
  limits: Record<string, unknown>;
  created_at: string;
}

export interface EngineStatus {
  mode: TradingMode;
  paper: boolean;
  live_execution_enabled: boolean;
  live_orders_allowed: boolean;
  live_status_note: string;
  paused: boolean;
  emergency_stop: boolean;
  emergency_stop_at: string | null;
  state: string;
  active_session: TradingSession | null;
  session_required_for_automation: boolean;
  broker_connected: boolean;
  data_source: string;
  simulation_mode?: boolean;
  market: Record<string, unknown>;
  selected_broker: string | null;
}

export interface PlanScenario {
  key: string;
  label: string;
  trades_won: number;
  trades_lost: number;
  net_pnl_inr: number;
  estimated_charges_inr: number;
  return_on_capital_pct: number;
  ending_equity_inr: number;
}

export interface PlanEstimate {
  inputs: {
    capital_inr: number;
    trades_per_day: number;
    per_trade_inr: number;
    stop_loss_pct: number;
    take_profit_pct: number;
    win_rate_pct: number;
    slippage_bps: number;
    daily_loss_limit_inr: number;
    max_per_slot_inr: number;
    max_trades_per_day: number;
    min_reward_risk: number;
  };
  per_trade: {
    budget_inr: number;
    invest_value_inr: number;
    estimated_buy_charges_inr: number;
    estimated_charges_if_target_inr: number;
    estimated_charges_if_stop_inr: number;
    total_outlay_inr: number;
    reserved_exit_charges_inr: number;
    target_value_inr: number;
    stop_value_inr: number;
    gross_profit_if_target_inr: number;
    net_profit_if_target_inr: number;
    net_loss_if_stop_inr: number;
    reward_risk_after_charges: number;
    meets_min_reward_risk: boolean;
    max_loss_pct_of_capital: number;
  };
  totals: {
    trades: number;
    total_trade_value_inr: number;
    total_outlay_inr: number;
    total_budget_inr: number;
    capital_covers_one_batch: boolean;
    estimated_charges_best_inr: number;
    estimated_charges_worst_inr: number;
    best_case_profit_inr: number;
    expected_profit_inr: number;
    max_loss_if_all_stops_inr: number;
    max_loss_allowed_today_inr: number;
    worst_case_loss_cap_inr: number;
    kill_switch_equity_floor_inr: number;
  };
  scenarios: PlanScenario[];
  notes: string[];
}

export interface Activity {
  id: number;
  created_at: string;
  kind: string;
  severity: string;
  message: string;
  data?: Record<string, unknown>;
}

export interface DashboardData {
  portfolio: PortfolioAccount;
  config: Config;
  mode: TradingMode;
  config_version: number;
  positions: Position[];
  recent_closed_positions: Position[];
  proposals: Proposal[];
  orders: Order[];
  executions: Execution[];
  activity: Activity[];
  latest_analysis: Analysis | null;
  engine: EngineStatus;
  sessions: TradingSession[];
  brokers: BrokerCard[];
  server_time: string;
}

export interface ScanResponse {
  analysis: Analysis;
  proposals: Proposal[];
  orders: Order[];
  auto_executed: number;
  session: TradingSession | null;
  new_entries_allowed: boolean;
  global_blocks: string[];
}

export interface PortfolioResponse {
  portfolio: PortfolioAccount;
  config: Config;
  positions: Position[];
  closed_positions: Position[];
  executions: Execution[];
  equity_curve: { time: string; equity_inr: number; net_pnl_inr: number }[];
  mode: TradingMode;
}

export interface MonitorResponse {
  signals: { symbol: string; price: number; exit_reason: string; qty: number }[];
  orders: Order[];
  proposals: Proposal[];
  error: string | null;
  positions: Position[];
  message: string;
}

export interface EngineActionResponse {
  [key: string]: unknown;
}

export interface DailyReport {
  report_type: string;
  date: string;
  timezone: string;
  currency: string;
  market: string;
  mode: string;
  broker: string;
  data_source: string;
  generated_at: string;
  starting_equity_basis: string;
  starting_equity_inr: number;
  ending_equity_inr: number;
  total_trades: number;
  successful_trades: number;
  losing_trades: number;
  open_positions_count: number;
  open_positions: Position[];
  exit_executions: number;
  buy_executions: number;
  buy_value_inr: number;
  sell_value_inr: number;
  realized_gross_pnl_inr: number;
  unrealized_pnl_inr: number;
  estimated_charges_inr: number;
  actual_charges_inr: number | null;
  charges_actual_available: boolean;
  charges_used_in_net_inr: number;
  charges_source: string;
  net_pnl_inr: number;
  realized_net_pnl_inr: number;
  daily_return_pct: number;
  daily_drawdown_pct: number;
  stop_loss_events: number;
  take_profit_events: number;
  rejected_orders: number;
  unverified_orders: number;
  unverified_executions: number;
  ai_decision_summary: Record<string, unknown>;
  risk_limits: Record<string, number>;
  risk_state: Record<string, unknown>;
  executions: Execution[];
  disclaimer: string;
  stored_at?: string;
}

export interface ReportListItem {
  date: string;
  net_pnl_inr: number;
  ending_equity_inr: number | null;
  total_trades: number;
  charges_source: string | null;
  generated_at: string;
  report: DailyReport;
}

export interface ConfigAuditItem {
  id: number;
  version: number;
  changed_at: string;
  changed_by: string;
  summary: string[];
  before?: Record<string, unknown>;
  after?: Record<string, unknown>;
}

export interface AuditItem {
  id: number;
  created_at: string;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  details: Record<string, unknown>;
  ip_address: string | null;
}

export interface AuditResponse {
  audit: AuditItem[];
  config_audit: ConfigAuditItem[];
}

export interface BrokerAccount {
  broker: string;
  fetched_at: string;
  profile: Record<string, unknown>;
  holdings: unknown[];
  positions: unknown[];
  margins: Record<string, unknown>;
  source: string;
}
