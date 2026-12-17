import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../services/api";
import { dateTime, inr, num, signedInr, titleCase } from "../services/format";
import type { PortfolioResponse } from "../services/types";
import type { PageProps } from "../pages/pageTypes";
import {
  Badge, Button, Card, EmptyState, ErrorBanner, LoadingState, Notice, Stat, StatusBadge,
} from "../components/ui";
import { EquityChart } from "../components/EquityChart";
import { Icon } from "../components/Icon";

export function PortfolioPage({ onNotify, onNavigate }: PageProps) {
  const [data, setData] = useState<PortfolioResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      setData(await api.trading.portfolio());
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load(true);
    }, 10000);
    return () => window.clearInterval(timer);
  }, [load]);

  async function monitor() {
    setBusy("monitor");
    try {
      const res = await api.trading.monitor();
      if (res.error) onNotify("bad", "Monitor could not load quotes: " + res.error);
      else if (res.orders.length > 0) onNotify("good", "Automated paper exit order(s): " + res.orders.length + ".");
      else if (res.proposals.length > 0) {
        onNotify("warn", "Exit proposal(s) created: " + res.proposals.length + ". Approve them in Trading.");
        onNavigate("trading");
      } else onNotify("good", "Monitor complete. No exit signal for open positions.");
      await load(true);
    } catch (err) {
      onNotify("bad", errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  if (loading && !data) {
    return <div className="page"><LoadingState label="Loading paper portfolio..." /></div>;
  }
  if (!data) {
    return <div className="page"><ErrorBanner message={error || "Portfolio data is unavailable."} onRetry={() => void load()} /></div>;
  }

  const p = data.portfolio;
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Portfolio and positions</h1>
          <p>
            Paper account for {p.day} IST. Realized profit is separated from unrealized profit. All fills and charges are
            simulated by the paper engine, not broker fills.
          </p>
        </div>
        <div className="row">
          <Button variant="secondary" onClick={() => void load()} loading={busy === "reload"}>
            <Icon name="refresh" size={14} /> Refresh
          </Button>
          <Button variant="primary" onClick={() => void monitor()} loading={busy === "monitor"}>
            Monitor for exit signals
          </Button>
        </div>
      </div>
      {error ? <ErrorBanner message={error} onRetry={() => void load()} /> : null}
      {p.kill_switch_active || p.daily_loss_breached ? (
        <Notice tone="bad">
          New entries are blocked: {p.kill_switch_active ? "kill-switch equity floor breached" : "daily loss limit reached"}.
          Open positions remain visible and can still be monitored.
        </Notice>
      ) : null}

      <div className="stats-grid">
        <Stat label="Equity" value={inr(p.equity_inr)} sub={"Peak " + inr(p.peak_equity_inr)} />
        <Stat label="Available cash" value={inr(p.available_cash_inr)} sub={"Total capital " + inr(p.total_capital_inr)} />
        <Stat label="Invested" value={inr(p.invested_inr)} sub={"Market value " + inr(p.current_portfolio_value_inr)} />
        <Stat label="Realized net today" value={signedInr(p.realized_net_today_inr)} tone={p.realized_net_today_inr > 0 ? "good" : p.realized_net_today_inr < 0 ? "bad" : undefined} sub={"Gross " + signedInr(p.realized_gross_today_inr)} />
        <Stat label="Unrealized P&L" value={signedInr(p.unrealized_pnl_inr)} tone={p.unrealized_pnl_inr > 0 ? "good" : p.unrealized_pnl_inr < 0 ? "bad" : undefined} sub="Open positions only" />
        <Stat label="Net P&L today" value={signedInr(p.net_pnl_inr)} tone={p.net_pnl_inr > 0 ? "good" : p.net_pnl_inr < 0 ? "bad" : undefined} sub={p.daily_return_pct.toFixed(2) + "% daily return"} />
        <Stat label="Estimated charges today" value={inr(p.charges_today_inr)} sub="Paper estimate" />
        <Stat label="Drawdown" value={p.drawdown_pct.toFixed(2) + "%"} sub={"Kill switch at " + inr(p.kill_switch_equity_inr)} />
      </div>

      <Card title="Paper equity curve" subtitle="Snapshots recorded after scans, fills and monitoring">
        <EquityChart points={data.equity_curve} />
      </Card>

      <div className="split">
        <Card
          title="Open positions"
          subtitle={data.positions.length + " open | " + p.slots_used + " of " + p.max_slots + " slots used"}
          actions={<Badge tone={p.new_entries_allowed ? "good" : "bad"}>{p.new_entries_allowed ? "New entries allowed" : "New entries blocked"}</Badge>}
        >
          {data.positions.length === 0 ? (
            <EmptyState title="No open paper positions" text="Approve a BUY proposal or authorize an automation session to open a simulated position." />
          ) : (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Symbol</th><th>Qty</th><th>Avg entry</th><th>Current</th><th>Stop</th><th>Target</th><th className="right">Unrealized P&L</th></tr></thead>
                <tbody>
                  {data.positions.map((pos) => (
                    <tr key={pos.id}>
                      <td><strong>{pos.symbol}</strong><div className="small muted">Opened {dateTime(pos.opened_at)}</div></td>
                      <td>{pos.quantity}</td>
                      <td>{num(pos.avg_entry_price)}</td>
                      <td>{num(pos.current_price)}</td>
                      <td>{pos.stop_loss !== null ? num(pos.stop_loss) : "-"}</td>
                      <td>{pos.take_profit !== null ? num(pos.take_profit) : "-"}</td>
                      <td className={"right " + (pos.pnl_inr >= 0 ? "pos" : "neg")}>
                        {signedInr(pos.pnl_inr)}<div className="small">{pos.pnl_pct.toFixed(2)}%</div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title="Risk budget" subtitle="Server-enforced limits for this account">
          <ul className="rule-list">
            <li><span>Total capital</span><span>{inr(p.total_capital_inr)}</span></li>
            <li><span>Maximum exposure</span><span>{inr(p.max_exposure_inr)}</span></li>
            <li><span>Max per slot</span><span>{inr(data.config.max_per_slot_inr)}</span></li>
            <li><span>Max stop loss / take profit</span><span>{data.config.stop_loss_pct}% / {data.config.take_profit_pct}%</span></li>
            <li><span>Daily loss limit</span><span>{inr(p.daily_loss_limit_inr)}</span></li>
            <li><span>Daily loss used</span><span>{inr(p.daily_loss_used_inr)} {p.daily_loss_breached ? "(BREACHED)" : ""}</span></li>
            <li><span>Kill switch equity</span><span>{inr(p.kill_switch_equity_inr)} {p.kill_switch_active ? "(ACTIVE)" : ""}</span></li>
            <li><span>Open slots</span><span>{p.slots_used} / {p.max_slots}</span></li>
          </ul>
        </Card>
      </div>

      <Card title="Closed positions" subtitle={data.closed_positions.length + " closed paper position(s)"}>
        {data.closed_positions.length === 0 ? (
          <EmptyState title="No closed positions yet" text="Closed paper trades show realized gross P&L and the exit reason." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Symbol</th><th>Qty</th><th>Avg entry</th><th>Exit price</th><th>Exit reason</th><th>Opened</th><th>Closed</th><th className="right">Realized gross P&L</th></tr></thead>
              <tbody>
                {data.closed_positions.map((pos) => (
                  <tr key={pos.id}>
                    <td><strong>{pos.symbol}</strong></td>
                    <td>{pos.quantity}</td>
                    <td>{num(pos.avg_entry_price)}</td>
                    <td>{num(pos.current_price)}</td>
                    <td>{pos.exit_reason ? <Badge tone="warn">{titleCase(pos.exit_reason)}</Badge> : "-"}</td>
                    <td className="nowrap">{dateTime(pos.opened_at)}</td>
                    <td className="nowrap">{dateTime(pos.closed_at)}</td>
                    <td className={"right " + (pos.pnl_inr >= 0 ? "pos" : "neg")}>{signedInr(pos.pnl_inr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Paper executions" subtitle="Simulated fills, estimated charges and source" actions={<Button variant="ghost" size="sm" onClick={() => onNavigate("orders")}>Orders and full history</Button>}>
        {data.executions.length === 0 ? (
          <EmptyState title="No paper executions yet" />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Time</th><th>Execution</th><th>Order</th><th>Qty</th><th>Price</th><th>Value</th><th>Charges</th><th>Source</th><th>Verified</th></tr></thead>
              <tbody>
                {data.executions.slice(0, 25).map((ex) => (
                  <tr key={ex.id}>
                    <td className="nowrap">{dateTime(ex.executed_at)}</td>
                    <td className="mono">{ex.broker_trade_id || ex.id}</td>
                    <td>#{ex.order_id}</td>
                    <td>{ex.qty}</td>
                    <td>{num(ex.price)}</td>
                    <td>{inr(ex.value_inr)}</td>
                    <td>{inr(ex.charges_estimated_inr)} <span className="small muted">({ex.charges_source})</span></td>
                    <td><Badge tone="neutral">{titleCase(ex.source)}</Badge></td>
                    <td><StatusBadge status={ex.verified ? "verified" : "unverified"} label={ex.verified ? "Yes" : "No"} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
