import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../services/api";
import { dateTime, inr, pct, signedInr, titleCase, todayIst } from "../services/format";
import type { DailyReport, ReportListItem } from "../services/types";
import type { PageProps } from "../pages/pageTypes";
import {
  Badge, Button, Card, EmptyState, ErrorBanner, KeyValue, LoadingState, Notice, Stat, StatusBadge,
} from "../components/ui";
import { Icon } from "../components/Icon";

function ReportView({ report }: { report: DailyReport }) {
  const ai = report.ai_decision_summary || {};
  const riskState = report.risk_state || {};
  const riskLimits = report.risk_limits || {};
  return (
    <div className="report-detail">
      <Notice tone="info">{report.disclaimer}</Notice>
      <div className="row-between">
        <div className="row">
          <Badge tone="info">{report.mode} mode</Badge>
          <Badge tone="neutral">Broker: {titleCase(report.broker)}</Badge>
          <Badge tone="neutral">Date: {report.date} IST</Badge>
          <Badge tone="neutral">Source: {report.data_source}</Badge>
          {typeof riskState.emergency_stop === "boolean" && riskState.emergency_stop ? <Badge tone="bad">Emergency stop was active</Badge> : null}
        </div>
        <span className="small muted">Generated {dateTime(report.generated_at)} IST {report.stored_at ? "| stored " + dateTime(report.stored_at) + " IST" : ""}</span>
      </div>

      <div className="stats-grid">
        <Stat label="Starting equity" value={inr(report.starting_equity_inr)} sub={titleCase(report.starting_equity_basis)} />
        <Stat label="Ending equity" value={inr(report.ending_equity_inr)} sub={"Daily return " + pct(report.daily_return_pct)} />
        <Stat label="Net paper P&L" value={signedInr(report.net_pnl_inr)} tone={report.net_pnl_inr > 0 ? "good" : report.net_pnl_inr < 0 ? "bad" : undefined} sub="Realized net plus unrealized" />
        <Stat label="Realized net P&L" value={signedInr(report.realized_net_pnl_inr)} tone={report.realized_net_pnl_inr > 0 ? "good" : report.realized_net_pnl_inr < 0 ? "bad" : undefined} sub={"Gross " + signedInr(report.realized_gross_pnl_inr)} />
        <Stat label="Unrealized P&L" value={signedInr(report.unrealized_pnl_inr)} tone={report.unrealized_pnl_inr > 0 ? "good" : report.unrealized_pnl_inr < 0 ? "bad" : undefined} sub={report.open_positions_count + " open position(s)"} />
        <Stat label="Closed trades" value={String(report.total_trades)} sub={report.successful_trades + " winning, " + report.losing_trades + " losing"} />
      </div>

      <div className="split">
        <Card title="Charges: estimate versus actual" subtitle="Estimated paper charges are used unless every execution has actual broker charges">
          <KeyValue label="Estimated charges"><strong>{inr(report.estimated_charges_inr)}</strong></KeyValue>
          <KeyValue label="Actual broker charges">
            {report.actual_charges_inr !== null && report.charges_actual_available ? (
              <strong>{inr(report.actual_charges_inr)}</strong>
            ) : (
              <Badge tone="warn">Not available</Badge>
            )}
          </KeyValue>
          <KeyValue label="Charges used in net P&L">{inr(report.charges_used_in_net_inr)}</KeyValue>
          <KeyValue label="Charges source"><Badge tone={report.charges_source === "actual_broker_charges" ? "good" : "neutral"}>{titleCase(report.charges_source)}</Badge></KeyValue>
          <p className="small muted" style={{ marginTop: 8 }}>
            Paper fills are simulated, not broker fills. Actual charges cannot be confirmed while live execution is disabled.
          </p>
        </Card>

        <Card title="P&L separation" subtitle="Realized profit is separated from open-position marks">
          <KeyValue label="Buy value">{inr(report.buy_value_inr)} ({report.buy_executions} execution(s))</KeyValue>
          <KeyValue label="Sell value">{inr(report.sell_value_inr)} ({report.exit_executions} execution(s))</KeyValue>
          <KeyValue label="Realized gross P&L">{signedInr(report.realized_gross_pnl_inr)}</KeyValue>
          <KeyValue label="Estimated charges used">{inr(report.charges_used_in_net_inr)}</KeyValue>
          <KeyValue label="Realized net P&L">{signedInr(report.realized_net_pnl_inr)}</KeyValue>
          <KeyValue label="Unrealized P&L (open)">{signedInr(report.unrealized_pnl_inr)}</KeyValue>
          <KeyValue label="Net paper P&L">{signedInr(report.net_pnl_inr)}</KeyValue>
        </Card>
      </div>

      <div className="split">
        <Card title="Risk events and trade quality">
          <KeyValue label="Stop-loss exits">{report.stop_loss_events}</KeyValue>
          <KeyValue label="Take-profit exits">{report.take_profit_events}</KeyValue>
          <KeyValue label="Rejected orders">{report.rejected_orders}</KeyValue>
          <KeyValue label="Unverified orders / executions">{report.unverified_orders} / {report.unverified_executions}</KeyValue>
          <KeyValue label="Daily drawdown">{pct(-Math.abs(report.daily_drawdown_pct), 2)}</KeyValue>
          <KeyValue label="Kill switch active">{riskState.kill_switch_active ? <Badge tone="bad">Yes</Badge> : <Badge tone="good">No</Badge>}</KeyValue>
          <KeyValue label="Daily loss breached">{riskState.daily_loss_breached ? <Badge tone="bad">Yes</Badge> : <Badge tone="good">No</Badge>}</KeyValue>
          <KeyValue label="Daily loss used">{inr(Number(riskState.daily_loss_used_inr || 0))}</KeyValue>
          <KeyValue label="Drawdown">{pct(-Math.abs(Number(riskState.drawdown_pct || 0)), 2)}</KeyValue>
        </Card>

        <Card title="AI decision summary" subtitle={String(ai.note || "Deterministic rules on broker data")}>
          <KeyValue label="Analyses run">{String(ai.analyses_run ?? 0)}</KeyValue>
          <KeyValue label="Latest analysis">#{String(ai.latest_analysis_id ?? "-")}</KeyValue>
          <p className="small soft" style={{ margin: "6px 0" }}>{String(ai.latest_summary || "No AI analysis was run today.")}</p>
          <KeyValue label="Proposals created">{String(ai.proposals_created ?? 0)}</KeyValue>
          <KeyValue label="Approved / executed">{String(ai.proposals_approved ?? 0)}</KeyValue>
          <KeyValue label="Rejected">{String(ai.proposals_rejected ?? 0)}</KeyValue>
          <KeyValue label="Blocked or expired">{String(ai.proposals_blocked ?? 0)}</KeyValue>
          <KeyValue label="Risk failures">{String(ai.risk_failures ?? 0)}</KeyValue>
          <KeyValue label="Stop / target alerts">{String(ai.stop_loss_alerts ?? 0)} / {String(ai.take_profit_alerts ?? 0)}</KeyValue>
          <KeyValue label="Strategy">{titleCase(String(ai.strategy || "-"))}</KeyValue>
        </Card>

        <Card title="Risk limits at report time">
          {Object.entries(riskLimits).map(([k, v]) => (
            <KeyValue key={k} label={titleCase(k)}>
              {k.includes("inr") ? inr(Number(v)) : k.includes("pct") ? Number(v).toFixed(2) + "%" : String(v)}
            </KeyValue>
          ))}
        </Card>
      </div>

      <Card title="Open positions at report time" subtitle={report.open_positions_count + " open"}>
        {report.open_positions.length === 0 ? (
          <EmptyState title="No open positions" />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Symbol</th><th>Qty</th><th>Avg entry</th><th>Current</th><th>Stop</th><th>Target</th><th className="right">Unrealized P&L</th></tr></thead>
              <tbody>
                {report.open_positions.map((pos) => (
                  <tr key={pos.id}>
                    <td><strong>{pos.symbol}</strong></td>
                    <td>{pos.quantity}</td>
                    <td>{inr(pos.avg_entry_price)}</td>
                    <td>{inr(pos.current_price)}</td>
                    <td>{pos.stop_loss !== null ? inr(pos.stop_loss) : "-"}</td>
                    <td>{pos.take_profit !== null ? inr(pos.take_profit) : "-"}</td>
                    <td className={"right " + (pos.pnl_inr >= 0 ? "pos" : "neg")}>{signedInr(pos.pnl_inr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Executions in this report" subtitle={report.executions.length + " paper execution(s)"}>
        {report.executions.length === 0 ? (
          <EmptyState title="No executions on this date" />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Time</th><th>Execution ID</th><th>Order</th><th>Qty</th><th>Price</th><th>Value</th><th>Est. charges</th><th>Actual charges</th><th>Source</th><th>Verified</th></tr></thead>
              <tbody>
                {report.executions.map((ex) => (
                  <tr key={ex.id}>
                    <td className="nowrap">{dateTime(ex.executed_at)}</td>
                    <td className="mono">{ex.broker_trade_id || ex.id}</td>
                    <td>#{ex.order_id}</td>
                    <td>{ex.qty}</td>
                    <td>{inr(ex.price)}</td>
                    <td>{inr(ex.value_inr)}</td>
                    <td>{inr(ex.charges_estimated_inr)}</td>
                    <td>{ex.charges_actual_inr !== null ? inr(ex.charges_actual_inr) : <span className="muted">Not available</span>}</td>
                    <td>{titleCase(ex.source)}</td>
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

export function ReportsPage({ onNotify }: PageProps) {
  const [items, setItems] = useState<ReportListItem[]>([]);
  const [selected, setSelected] = useState<DailyReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [date, setDate] = useState(todayIst());

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await api.reports.list();
      setItems(res.reports);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function generate() {
    setBusy("generate");
    try {
      const res = await api.reports.generate(date || undefined);
      setSelected(res.report);
      onNotify("good", "Daily report generated for " + res.report.date + ". Net paper P&L " + signedInr(res.report.net_pnl_inr) + ".");
      await load(true);
    } catch (err) {
      onNotify("bad", errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function view(day: string) {
    setBusy("view-" + day);
    try {
      const res = await api.reports.get(day);
      setSelected(res.report);
    } catch (err) {
      onNotify("bad", errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  if (loading && items.length === 0) {
    return <div className="page"><LoadingState label="Loading daily reports..." /></div>;
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Daily reports</h1>
          <p>
            Reports separate realized and unrealized P&L, and estimated and actual charges. Every report is generated
            from persisted paper activity for one IST trading day.
          </p>
        </div>
        <div className="row">
          <input
            className="input"
            type="date"
            value={date}
            max={todayIst()}
            onChange={(e) => setDate(e.target.value)}
            aria-label="Report date"
            style={{ width: 160 }}
          />
          <Button variant="primary" onClick={() => void generate()} loading={busy === "generate"}>
            <Icon name="report" size={14} /> Generate report
          </Button>
          <Button variant="secondary" onClick={() => void load()} loading={busy === "reload"}>
            <Icon name="refresh" size={14} /> Reload
          </Button>
        </div>
      </div>
      {error ? <ErrorBanner message={error} onRetry={() => void load()} /> : null}

      <Card title="Saved reports" subtitle={items.length + " daily report(s), newest first"}>
        {items.length === 0 ? (
          <EmptyState title="No reports generated yet" text="Choose a date (today by default) and generate a report. You can regenerate a day to refresh it." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Date</th><th>Net paper P&L</th><th>Ending equity</th><th>Closed trades</th><th>Charges source</th><th>Generated</th><th></th></tr></thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.date}>
                    <td><strong>{item.date}</strong></td>
                    <td className={item.net_pnl_inr >= 0 ? "pos" : "neg"}>{signedInr(item.net_pnl_inr)}</td>
                    <td>{item.ending_equity_inr !== null ? inr(item.ending_equity_inr) : "-"}</td>
                    <td>{item.total_trades}</td>
                    <td><Badge tone={item.charges_source === "actual_broker_charges" ? "good" : "neutral"}>{titleCase(item.charges_source || "-")}</Badge></td>
                    <td className="nowrap">{dateTime(item.generated_at)}</td>
                    <td className="right">
                      <Button variant="secondary" size="sm" onClick={() => void view(item.date)} loading={busy === "view-" + item.date}>
                        View
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {selected ? (
        <Card title={"Report for " + selected.date} subtitle="Full daily report">
          <ReportView report={selected} />
        </Card>
      ) : (
        <Card title="Report detail">
          <EmptyState title="Select or generate a report" text="Pick a saved report above, or generate a report for the chosen date." />
        </Card>
      )}
    </div>
  );
}
