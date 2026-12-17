import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../services/api";
import {
  compactNumber, dateTime, inr, num, signedInr, statusTone, timeOnly, titleCase,
} from "../services/format";
import { MODE_INFO } from "../services/forms";
import type { DashboardData, Proposal } from "../services/types";
import type { PageProps } from "../pages/pageTypes";
import {
  Badge, Button, Card, EmptyState, ErrorBanner, KeyValue, LoadingState, Notice, Stat, StatusBadge,
} from "../components/ui";
import { Icon } from "../components/Icon";
import { ProposalCard } from "../trading/ProposalCard";
import { SessionAuthorizeModal } from "../trading/SessionAuthorizeModal";

export function DashboardPage({ onNotify, onNavigate }: PageProps) {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [modalOpen, setModalOpen] = useState(false);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await api.trading.dashboard();
      setData(res);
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

  async function runAction(key: string, fn: () => Promise<void>) {
    setBusyKey(key);
    try {
      await fn();
    } catch (err) {
      onNotify("bad", errorMessage(err));
    } finally {
      setBusyKey(null);
    }
  }

  function scan() {
    return runAction("scan", async () => {
      const res = await api.trading.scan();
      const msg =
        res.analysis.status === "analysis_only"
          ? "Analysis complete. " + res.analysis.eligible_count + " eligible candidate(s). No orders in Analysis Only mode."
          : res.analysis.status === "awaiting_session"
            ? "Analysis complete. Automation needs an authorized session before any paper order."
            : "Scan complete. " + res.proposals.length + " proposal(s), " + res.orders.length + " paper order(s).";
      onNotify(res.global_blocks.length ? "warn" : "good", msg);
      await load(true);
    });
  }

  function monitor() {
    return runAction("monitor", async () => {
      const res = await api.trading.monitor();
      if (res.error) onNotify("bad", "Monitor could not load quotes: " + res.error);
      else onNotify("good", "Monitor complete. " + res.signals.length + " exit signal(s), " + res.orders.length + " paper exit order(s).");
      await load(true);
    });
  }

  function approve(p: Proposal) {
    return runAction("approve-" + p.id, async () => {
      try {
        const res = await api.trading.approveProposal(p.id);
        onNotify("good", "Paper " + res.order.side + " order " + res.order.status + " for " + res.order.symbol + " at " + inr(res.order.avg_fill_price) + ". Estimated charges " + inr(res.order.charges_estimated_inr) + ".");
      } catch (err) {
        onNotify("bad", errorMessage(err));
      }
      await load(true);
    });
  }

  function reject(p: Proposal) {
    return runAction("reject-" + p.id, async () => {
      await api.trading.rejectProposal(p.id);
      onNotify("info", "Proposal for " + p.symbol + " rejected.");
      await load(true);
    });
  }

  function togglePause() {
    if (!data) return;
    const wasPaused = data.engine.paused;
    return runAction("pause", async () => {
      if (wasPaused) await api.trading.resume();
      else await api.trading.pause();
      onNotify(wasPaused ? "good" : "warn", wasPaused ? "AI analysis resumed." : "AI paused. Open positions are still monitored.");
      await load(true);
    });
  }

  function stopAutomation() {
    return runAction("stop", async () => {
      const res = await api.trading.stopAutomation();
      onNotify("warn", "Automation stopped. " + (res.stopped_sessions || 0) + " active session(s) revoked.");
      await load(true);
    });
  }

  if (loading && !data) {
    return <div className="page"><LoadingState label="Loading your trading desk..." /></div>;
  }
  if (!data) {
    return (
      <div className="page">
        <ErrorBanner message={error || "Dashboard data is unavailable."} onRetry={() => void load()} />
      </div>
    );
  }

  const p = data.portfolio;
  const engine = data.engine;
  const analysis = data.latest_analysis;
  const payload = analysis?.payload;
  const pending = data.proposals.filter((x) => x.status === "proposed");
  const decided = data.proposals.filter((x) => x.status !== "proposed").slice(0, 8);
  const modeInfo = MODE_INFO[data.mode];
  const slotPct = p.max_slots ? Math.min(100, (p.slots_used / p.max_slots) * 100) : 0;
  const lossPct = p.daily_loss_limit_inr ? Math.min(100, (p.daily_loss_used_inr / p.daily_loss_limit_inr) * 100) : 0;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Trading dashboard</h1>
          <p>
            Left: your human control panel. Right: the AI discovery workspace. Every order here is a simulated paper
            order. Live execution is disabled.
          </p>
        </div>
        <div className="row">
          <Button variant="secondary" onClick={() => void load()} loading={busyKey === "refresh"} title="Reload dashboard">
            <Icon name="refresh" size={14} /> Refresh
          </Button>
          <Button variant="primary" onClick={() => void scan()} loading={busyKey === "scan"} disabled={engine.paused}>
            <Icon name="spark" size={14} /> Run scan
          </Button>
          <Button variant="secondary" onClick={() => void monitor()} loading={busyKey === "monitor"}>
            Monitor positions
          </Button>
        </div>
      </div>

      {error ? <ErrorBanner message={error} onRetry={() => void load()} /> : null}
      {engine.emergency_stop ? (
        <Notice tone="bad">
          <strong>Emergency stop is active.</strong> All new order submissions are blocked. Open positions are not sold
          automatically. Use the reset button in the top bar and type RESET to clear it.
        </Notice>
      ) : null}
      {!engine.broker_connected ? (
        <Notice tone="warn">
          <strong>No broker is connected.</strong> Connect Groww or Angel One to load broker market data.{" "}
          <button type="button" className="link-btn" onClick={() => onNavigate("brokers")}>Open broker connections</button>
        </Notice>
      ) : null}
      {p.kill_switch_active || p.daily_loss_breached ? (
        <Notice tone="bad">
          New entries are blocked: {p.kill_switch_active ? "equity is below the kill-switch floor" : "the daily loss limit is reached"}.
        </Notice>
      ) : null}

      <div className="stats-grid">
        <Stat label="Paper equity" value={inr(p.equity_inr)} sub={p.open_positions_count + " open position(s)"} />
        <Stat label="Net P&L today" value={signedInr(p.net_pnl_inr)} tone={p.net_pnl_inr > 0 ? "good" : p.net_pnl_inr < 0 ? "bad" : undefined} sub={p.daily_return_pct.toFixed(2) + "% on day-start equity"} />
        <Stat label="Realized net today" value={signedInr(p.realized_net_today_inr)} sub={"Gross " + signedInr(p.realized_gross_today_inr)} />
        <Stat label="Unrealized P&L" value={signedInr(p.unrealized_pnl_inr)} tone={p.unrealized_pnl_inr > 0 ? "good" : p.unrealized_pnl_inr < 0 ? "bad" : undefined} sub="Open positions mark-to-market" />
        <Stat label="Available cash" value={inr(p.available_cash_inr)} sub={"Total capital " + inr(p.total_capital_inr)} />
        <Stat label="Estimated charges today" value={inr(p.charges_today_inr)} sub="Paper simulator estimate, not broker billed" />
      </div>

      <div className="workspace-grid">
        <div className="column-stack">
          <Card
            title="Human control panel"
            subtitle="Mode, safety controls and session state"
            actions={<StatusBadge status={engine.state} label={titleCase(engine.state)} />}
          >
            <div className="stack">
              <KeyValue label="Current mode">
                <Badge tone={data.mode === "automation" ? "warn" : data.mode === "approval" ? "info" : "neutral"}>
                  {modeInfo.short}: {modeInfo.name}
                </Badge>
              </KeyValue>
              <p className="small muted">{modeInfo.detail}</p>
              <KeyValue label="Broker connection">
                <StatusBadge status={engine.broker_connected ? "connected" : "disconnected"} label={engine.broker_connected ? "Connected: " + engine.data_source : "Disconnected"} />
              </KeyValue>
              <KeyValue label="Active session">
                {engine.active_session ? (
                  <Badge tone="good">Until {timeOnly(engine.active_session.expires_at)} IST</Badge>
                ) : (
                  <Badge tone="neutral">None</Badge>
                )}
              </KeyValue>
              <KeyValue label="AI paused">
                <Badge tone={engine.paused ? "warn" : "good"}>{engine.paused ? "Paused" : "Running"}</Badge>
              </KeyValue>
              <div className="broker-actions">
                <Button variant="secondary" size="sm" onClick={() => void togglePause()} loading={busyKey === "pause"}>
                  <Icon name={engine.paused ? "play" : "pause"} size={13} /> {engine.paused ? "Resume AI" : "Pause AI"}
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => setModalOpen(true)}
                  disabled={data.mode !== "automation" || engine.emergency_stop}
                  title={data.mode !== "automation" ? "Switch to Bounded Automation mode first" : "Authorize a paper automation session"}
                >
                  Authorize session
                </Button>
                {engine.active_session ? (
                  <Button variant="danger" size="sm" onClick={() => void stopAutomation()} loading={busyKey === "stop"}>
                    <Icon name="stop" size={12} /> Stop automation
                  </Button>
                ) : null}
                <Button variant="ghost" size="sm" onClick={() => onNavigate("trading")}>Mode and session controls</Button>
              </div>
              {data.mode !== "automation" ? (
                <p className="small muted">Authorize session is available only in Bounded Automation mode.</p>
              ) : null}
            </div>
          </Card>

          <Card
            title="Risk budget"
            subtitle={"Configuration version " + data.config_version}
            actions={<Badge tone={p.new_entries_allowed ? "good" : "bad"}>{p.new_entries_allowed ? "New entries allowed" : "New entries blocked"}</Badge>}
          >
            <ul className="rule-list">
              <li><span>Total capital</span><span>{inr(p.total_capital_inr)}</span></li>
              <li><span>Available cash</span><span>{inr(p.available_cash_inr)}</span></li>
              <li><span>Invested / exposure</span><span>{inr(p.invested_inr)} of {inr(data.config.max_exposure_inr)}</span></li>
              <li><span>Max per slot</span><span>{inr(data.config.max_per_slot_inr)}</span></li>
              <li><span>Max stop / take profit</span><span>{data.config.stop_loss_pct}% / {data.config.take_profit_pct}%</span></li>
              <li><span>Kill switch floor</span><span>{inr(p.kill_switch_equity_inr)} {p.kill_switch_active ? "(ACTIVE)" : ""}</span></li>
            </ul>
            <div style={{ marginTop: 12 }}>
              <div className="row-between small">
                <span className="soft">Slots used</span>
                <strong>{p.slots_used} / {p.max_slots}</strong>
              </div>
              <div className={"risk-meter" + (slotPct >= 90 ? " warn" : "")}><div style={{ width: slotPct + "%" }} /></div>
            </div>
            <div style={{ marginTop: 10 }}>
              <div className="row-between small">
                <span className="soft">Daily loss used</span>
                <strong>{inr(p.daily_loss_used_inr)} / {inr(p.daily_loss_limit_inr)}</strong>
              </div>
              <div className={"risk-meter" + (lossPct >= 80 ? " bad" : lossPct >= 50 ? " warn" : "")}><div style={{ width: lossPct + "%" }} /></div>
            </div>
            <div className="row" style={{ marginTop: 12 }}>
              <Badge tone="info">No leverage</Badge>
              <Badge tone="info">No F&O</Badge>
              <Badge tone="info">No short selling</Badge>
              <Badge tone="neutral">Paper only</Badge>
            </div>
          </Card>

          <Card
            title="Open positions"
            subtitle={p.open_positions_count + " open"}
            actions={<Button variant="ghost" size="sm" onClick={() => onNavigate("portfolio")}>Portfolio</Button>}
          >
            {data.positions.length === 0 ? (
              <EmptyState title="No open paper positions" text="Approved paper buys and automated session entries appear here." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Symbol</th><th>Qty</th><th>Avg</th><th>LTP</th><th className="right">P&L</th></tr></thead>
                  <tbody>
                    {data.positions.map((pos) => (
                      <tr key={pos.id}>
                        <td>
                          <strong>{pos.symbol}</strong>
                          <div className="small muted">Stop {pos.stop_loss ? num(pos.stop_loss) : "-"} / Target {pos.take_profit ? num(pos.take_profit) : "-"}</div>
                        </td>
                        <td>{pos.quantity}</td>
                        <td>{num(pos.avg_entry_price)}</td>
                        <td>{num(pos.current_price)}</td>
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
        </div>

        <div className="column-stack">
          <Card
            title="AI stock discovery workspace"
            subtitle="Deterministic rules on broker candles, with explanations for every decision"
            actions={
              <>
                <Button variant="primary" size="sm" onClick={() => void scan()} loading={busyKey === "scan"} disabled={engine.paused || !engine.broker_connected}>
                  <Icon name="spark" size={13} /> Run scan
                </Button>
                <Button variant="secondary" size="sm" onClick={() => void monitor()} loading={busyKey === "monitor"}>
                  Monitor positions
                </Button>
              </>
            }
          >
            {!analysis ? (
              <EmptyState
                title="No AI analysis yet"
                text={engine.broker_connected ? "Run a scan to rank NSE cash equities and show why candidates passed or failed." : "Connect a broker, then run a scan to discover candidates."}
              />
            ) : (
              <div className="stack">
                <div className="row-between">
                  <div className="row">
                    <Badge tone="info">Analysis #{analysis.id}</Badge>
                    <StatusBadge status={analysis.status} />
                    <Badge tone={analysis.data_fresh ? "good" : "bad"}>{analysis.data_fresh ? "Fresh data" : "Stale data"}</Badge>
                    <Badge tone={analysis.market_open ? "good" : "warn"}>{analysis.market_open ? "Market open" : "Market closed"}</Badge>
                    <Badge tone="neutral">Source: {analysis.data_source || "none"}</Badge>
                  </div>
                  <span className="small muted">{dateTime(analysis.created_at)} IST</span>
                </div>
                <p className="soft">{analysis.summary}</p>
                {payload && payload.global_blocks.length > 0 ? (
                  <Notice tone="warn">
                    <strong>Global blocks:</strong> {payload.global_blocks.join(", ")}. {payload.global_block_explanation.join(" ")}
                  </Notice>
                ) : null}
                {payload ? (
                  <div className="row small muted">
                    <span>{payload.candidates_total} universe symbols</span>
                    <span>|</span>
                    <span>{payload.fetched} fetched</span>
                    <span>|</span>
                    <span>{payload.signal_candidates} signal candidates</span>
                    <span>|</span>
                    <span>{payload.eligible_count} eligible</span>
                    <span>|</span>
                    <span>{payload.rejected_count} rejected</span>
                    <span>|</span>
                    <span>Data as of {dateTime(payload.data_as_of)}</span>
                  </div>
                ) : null}

                {pending.length > 0 ? (
                  <div>
                    <h3 style={{ fontSize: 14, marginBottom: 8 }}>Awaiting your approval ({pending.length})</h3>
                    <div className="decision-list">
                      {pending.map((prop) => (
                        <ProposalCard
                          key={prop.id}
                          proposal={prop}
                          busy={busyKey === "approve-" + prop.id || busyKey === "reject-" + prop.id}
                          onApprove={(id) => void approve(data.proposals.find((x) => x.id === id) || prop)}
                          onReject={(id) => void reject(data.proposals.find((x) => x.id === id) || prop)}
                        />
                      ))}
                    </div>
                  </div>
                ) : null}

                {payload ? (
                  <>
                    <div>
                      <h3 style={{ fontSize: 14, marginBottom: 8 }}>Ranked signal candidates</h3>
                      {payload.opportunities.length === 0 ? (
                        <EmptyState title="No signal candidates this scan" text="No symbol passed the indicator and liquidity filters. Review rejected candidates below." />
                      ) : (
                        <div className="decision-list">
                          {payload.opportunities.map((opp) => (
                            <article key={opp.symbol} className={"decision-card " + (opp.allowed ? "allowed" : "blocked")}>
                              <div className="decision-head">
                                <div className="row">
                                  <span className="symbol">{opp.symbol}</span>
                                  <Badge tone="neutral">Rank #{opp.rank}</Badge>
                                  <Badge tone="neutral">{opp.sector}</Badge>
                                  <Badge tone="info">Score {num(opp.score)}</Badge>
                                  <Badge tone={opp.allowed ? "good" : "bad"}>{opp.allowed ? "Eligible" : "Blocked"}</Badge>
                                  {opp.selected_for_proposal ? <Badge tone="good">Selected for proposal</Badge> : null}
                                </div>
                                <div className="small muted">{opp.name}</div>
                              </div>
                              <div className="trade-metrics">
                                <div className="metric"><span>Entry</span><strong>{inr(opp.proposed.entry_price)}</strong></div>
                                <div className="metric"><span>Qty</span><strong>{opp.proposed.qty}</strong></div>
                                <div className="metric"><span>Stop</span><strong>{inr(opp.proposed.stop_loss)}</strong></div>
                                <div className="metric"><span>Target</span><strong>{inr(opp.proposed.take_profit)}</strong></div>
                                <div className="metric"><span>Outlay</span><strong>{inr(opp.proposed.total_outlay_inr)}</strong></div>
                                <div className="metric"><span>Charges est.</span><strong>{inr(opp.proposed.estimated_charges_inr)}</strong></div>
                                <div className="metric"><span>Risk / reward</span><strong>{num(opp.proposed.risk_reward)}</strong></div>
                                <div className="metric"><span>Max planned loss</span><strong>{inr(opp.proposed.planned_max_loss_inr)}</strong></div>
                              </div>
                              {opp.blocking_explanation.length > 0 ? (
                                <Notice tone="warn">{opp.blocking_explanation.join(" ")}</Notice>
                              ) : null}
                              <ul className="explain-list">
                                {opp.reasons.map((line, idx) => <li key={idx}>{line}</li>)}
                              </ul>
                              <div className="chip-row" style={{ marginTop: 8 }}>
                                <span className="chip">RSI {num(Number(opp.indicators.rsi14))}</span>
                                <span className="chip">SMA9 {num(Number(opp.indicators.sma9))}</span>
                                <span className="chip">SMA20 {num(Number(opp.indicators.sma20))}</span>
                                <span className="chip">ATR% {num(Number(opp.indicators.atr_pct), 2)}</span>
                                <span className="chip">Vol x {num(Number(opp.indicators.volume_ratio), 2)}</span>
                                <span className="chip">Turnover {compactNumber(Number(opp.indicators.turnover_estimate_inr))}</span>
                              </div>
                            </article>
                          ))}
                        </div>
                      )}
                    </div>
                    {payload.rejected.length > 0 ? (
                      <div>
                        <h3 style={{ fontSize: 14, marginBottom: 8 }}>Rejected candidates and reasons ({payload.rejected.length})</h3>
                        <div className="decision-list">
                          {payload.rejected.map((row) => (
                            <div className="decision-card blocked" key={row.symbol}>
                              <div className="decision-head">
                                <div className="row">
                                  <strong>{row.symbol}</strong>
                                  <span className="small muted">{row.name}</span>
                                </div>
                                <div className="chip-row">
                                  {row.reasons.map((r) => <span className="chip chip-bad" key={r}>{r}</span>)}
                                </div>
                              </div>
                              <ul className="explain-list">
                                {row.explanation.map((line, idx) => <li key={idx}>{line}</li>)}
                              </ul>
                            </div>
                          ))}
                        </div>
                      </div>
                    ) : null}
                    <p className="small muted">{payload.strategy_note}</p>
                  </>
                ) : null}

                {decided.length > 0 ? (
                  <div>
                    <h3 style={{ fontSize: 14, marginBottom: 8 }}>Recent proposal decisions</h3>
                    <div className="table-wrap">
                      <table>
                        <thead><tr><th>Symbol</th><th>Side</th><th>Status</th><th>Qty</th><th>Price</th><th>Reason</th></tr></thead>
                        <tbody>
                          {decided.map((prop) => (
                            <tr key={prop.id}>
                              <td><strong>{prop.symbol}</strong></td>
                              <td>{prop.side}</td>
                              <td><StatusBadge status={prop.status} /></td>
                              <td>{prop.qty}</td>
                              <td>{num(prop.price)}</td>
                              <td className="small soft">{prop.reason || "-"}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ) : null}
              </div>
            )}
          </Card>

          <Card
            title="Recent paper orders"
            subtitle="Simulated fills with estimated charges"
            actions={<Button variant="ghost" size="sm" onClick={() => onNavigate("orders")}>All orders</Button>}
          >
            {data.orders.length === 0 ? (
              <EmptyState title="No paper orders yet" text="Orders appear when you approve a proposal or run an authorized automation session." />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Qty</th><th>Fill</th><th>Status</th><th className="right">Est. charges</th></tr></thead>
                  <tbody>
                    {data.orders.slice(0, 8).map((order) => (
                      <tr key={order.id}>
                        <td className="nowrap">{timeOnly(order.created_at)}</td>
                        <td><strong>{order.symbol}</strong><div className="small muted">Paper simulator</div></td>
                        <td><Badge tone={order.side === "BUY" ? "info" : "warn"}>{order.side}</Badge></td>
                        <td>{order.filled_qty}/{order.qty}</td>
                        <td>{order.avg_fill_price ? num(order.avg_fill_price) : "-"}</td>
                        <td><StatusBadge status={order.status} /></td>
                        <td className="right">{inr(order.charges_estimated_inr)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <Card title="Activity feed" subtitle="Newest decisions, risk events and session actions">
            {data.activity.length === 0 ? (
              <EmptyState title="No activity yet" />
            ) : (
              <div className="stack" style={{ gap: 8 }}>
                {data.activity.slice(0, 12).map((ev) => (
                  <div className="row" key={ev.id} style={{ alignItems: "flex-start" }}>
                    <Badge tone={ev.severity === "critical" || ev.severity === "error" ? "bad" : ev.severity === "warning" ? "warn" : ev.severity === "success" ? "good" : "neutral"}>
                      {titleCase(ev.kind)}
                    </Badge>
                    <div className="grow">
                      <div>{ev.message}</div>
                      <div className="small muted">{dateTime(ev.created_at)} IST</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>

      <SessionAuthorizeModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        defaultBroker={engine.selected_broker}
        onNotify={onNotify}
        onAuthorized={() => void load(true)}
      />
    </div>
  );
}
