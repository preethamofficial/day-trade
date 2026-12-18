import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../services/api";
import { dateTime, inr, num, timeOnly, titleCase } from "../services/format";
import { MODE_INFO } from "../services/forms";
import type { DashboardData, TradingMode, TradingSession } from "../services/types";
import type { PageProps } from "../pages/pageTypes";
import {
  Badge, Button, Card, EmptyState, ErrorBanner, KeyValue, LoadingState, Notice, StatusBadge,
} from "../components/ui";
import { Icon } from "../components/Icon";
import { ProposalCard } from "./ProposalCard";
import { SessionAuthorizeModal } from "./SessionAuthorizeModal";

export function TradingPage({ onNotify, onNavigate }: PageProps) {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [modalOpen, setModalOpen] = useState(false);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      setData(await api.trading.dashboard());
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
    }, 8000);
    return () => window.clearInterval(timer);
  }, [load]);

  async function action(key: string, fn: () => Promise<void>) {
    setBusyKey(key);
    try {
      await fn();
    } catch (err) {
      onNotify("bad", errorMessage(err));
    } finally {
      setBusyKey(null);
    }
  }

  function changeMode(mode: TradingMode) {
    if (!data || data.mode === mode) return;
    return action("mode-" + mode, async () => {
      const res = await api.config.update({ mode });
      onNotify(mode === "automation" ? "warn" : "good", "Mode changed to " + MODE_INFO[mode].name + " (config version " + res.config_version + ").");
      await load(true);
    });
  }

  function scan() {
    return action("scan", async () => {
      const res = await api.trading.scan();
      onNotify(res.global_blocks.length ? "warn" : "good", "Scan complete: " + res.analysis.eligible_count + " eligible, " + res.proposals.length + " proposal(s), " + res.orders.length + " paper order(s).");
      await load(true);
    });
  }

  function monitor() {
    return action("monitor", async () => {
      const res = await api.trading.monitor();
      if (res.error) onNotify("bad", "Monitor error: " + res.error);
      else onNotify("good", "Monitor complete: " + res.signals.length + " exit signal(s), " + res.orders.length + " paper exit(s).");
      await load(true);
    });
  }

  function tick() {
    return action("tick", async () => {
      const res = await api.trading.tick();
      const status = String(res.status || "unknown");
      onNotify(
        status === "ok" ? "good" : "warn",
        status === "ok" ? "Automation tick completed inside the authorized session." : String(res.message || "Tick status: " + status),
      );
      await load(true);
    });
  }

  function pauseResume() {
    if (!data) return;
    const paused = data.engine.paused;
    return action("pause", async () => {
      if (paused) await api.trading.resume();
      else await api.trading.pause();
      onNotify(paused ? "good" : "warn", paused ? "AI analysis resumed." : "AI paused. Open positions are still monitored.");
      await load(true);
    });
  }

  function stopAutomation() {
    return action("stop", async () => {
      const res = await api.trading.stopAutomation();
      onNotify("warn", "Automation stopped. " + (res.stopped_sessions || 0) + " session(s) revoked.");
      await load(true);
    });
  }

  function revoke(session: TradingSession) {
    return action("revoke-" + session.id, async () => {
      const res = await api.trading.revokeSession(session.id);
      onNotify("warn", "Session #" + res.session.id + " revoked. Automated orders are disabled.");
      await load(true);
    });
  }

  function approve(id: number) {
    return action("approve-" + id, async () => {
      try {
        const res = await api.trading.approveProposal(id);
        onNotify("good", "Paper order " + res.order.status + ": " + res.order.side + " " + res.order.symbol + " at " + inr(res.order.avg_fill_price) + ".");
      } catch (err) {
        onNotify("bad", errorMessage(err));
      }
      await load(true);
    });
  }

  function reject(id: number) {
    return action("reject-" + id, async () => {
      await api.trading.rejectProposal(id);
      onNotify("info", "Proposal #" + id + " rejected.");
      await load(true);
    });
  }

  if (loading && !data) {
    return <div className="page"><LoadingState label="Loading trading controls..." /></div>;
  }
  if (!data) {
    return <div className="page"><ErrorBanner message={error || "Trading controls are unavailable."} onRetry={() => void load()} /></div>;
  }

  const engine = data.engine;
  const pending = data.proposals.filter((p) => p.status === "proposed");
  const analysis = data.latest_analysis;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Trading and analysis</h1>
          <p>
            Choose an operating mode, authorize a bounded paper automation session, and approve or reject AI
            proposals. The backend enforces every risk limit again at order time.
          </p>
        </div>
        <div className="row">
          <Button variant="secondary" onClick={() => void monitor()} loading={busyKey === "monitor"}>Monitor positions</Button>
          <Button variant="primary" onClick={() => void scan()} loading={busyKey === "scan"} disabled={engine.paused || !engine.broker_connected}>
            <Icon name="spark" size={14} /> Run scan
          </Button>
        </div>
      </div>

      {error ? <ErrorBanner message={error} onRetry={() => void load()} /> : null}
      {engine.emergency_stop ? (
        <Notice tone="bad">
          <strong>Emergency stop is active.</strong> New orders and new automation sessions are blocked until you reset
          it from the top bar with the typed word RESET.
        </Notice>
      ) : null}
      {engine.simulation_mode ? (
        <Notice tone="info">
          <strong>Practice simulator mode is on.</strong> Market data and prices are simulated, not live NSE data. While a
          session is active, the server runs an automation tick about every 15 seconds. You can also run a tick now.
        </Notice>
      ) : null}
      {!engine.broker_connected && !engine.simulation_mode ? (
        <Notice tone="warn">
          <strong>No broker connected.</strong> Market data is unavailable. Connect a broker, or turn on the practice
          simulator in{" "}
          <button type="button" className="link-btn" onClick={() => onNavigate("planner")}>Plan and test</button>.
        </Notice>
      ) : null}

      <Card
        title="Operating mode"
        subtitle="Mode switches take effect immediately. Leaving Bounded Automation revokes any active session."
        actions={<Badge tone="neutral">Paper orders only</Badge>}
      >
        <div className="mode-cards">
          {(Object.keys(MODE_INFO) as TradingMode[]).map((mode) => (
            <button
              key={mode}
              type="button"
              className={"mode-card" + (data.mode === mode ? " active" : "")}
              onClick={() => void changeMode(mode)}
              disabled={busyKey !== null}
              aria-pressed={data.mode === mode}
            >
              <div className="row-between">
                <Badge tone={data.mode === mode ? "info" : "neutral"}>{MODE_INFO[mode].short}</Badge>
                {data.mode === mode ? <Badge tone="good">Current mode</Badge> : null}
              </div>
              <strong>{MODE_INFO[mode].name}</strong>
              <span>{MODE_INFO[mode].detail}</span>
            </button>
          ))}
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          <Badge tone={engine.paused ? "warn" : "good"}>{engine.paused ? "AI paused" : "AI running"}</Badge>
          <Badge tone="neutral">Engine state: {titleCase(engine.state)}</Badge>
          <Button variant="secondary" size="sm" onClick={() => void pauseResume()} loading={busyKey === "pause"}>
            <Icon name={engine.paused ? "play" : "pause"} size={13} /> {engine.paused ? "Resume AI" : "Pause AI"}
          </Button>
          <Button variant="ghost" size="sm" onClick={() => onNavigate("dashboard")}>Open AI workspace</Button>
        </div>
      </Card>

      <div className="split">
        <Card
          title="Bounded automation session"
          subtitle="Explicit typed yes, broker-specific, time-limited and revocable"
          actions={<StatusBadge status={engine.active_session ? "active" : engine.state} label={engine.active_session ? "Session active" : titleCase(engine.state)} />}
          tone={engine.active_session ? "good" : undefined}
        >
          <div className="stack">
            {engine.active_session ? (
              <>
                <KeyValue label="Session">#{engine.active_session.id}</KeyValue>
                <KeyValue label="Broker"><Badge tone="info">{titleCase(engine.active_session.broker)}</Badge></KeyValue>
                <KeyValue label="Authorized by">{engine.active_session.authorized_by}</KeyValue>
                <KeyValue label="Expires">{timeOnly(engine.active_session.expires_at)} IST</KeyValue>
                <KeyValue label="Paper only"><Badge tone="good">Yes</Badge></KeyValue>
                <KeyValue label="Max capital">{inr(Number(engine.active_session.limits.max_capital_inr || 0))}</KeyValue>
                <KeyValue label="Max loss">{inr(Number(engine.active_session.limits.max_loss_inr || 0))}</KeyValue>
                <KeyValue label="Max trades">{String(engine.active_session.limits.max_trades_per_day ?? "-")}</KeyValue>
                <KeyValue label="Allowed symbols">
                  {Array.isArray(engine.active_session.limits.symbols) && (engine.active_session.limits.symbols as string[]).length > 0
                    ? (engine.active_session.limits.symbols as string[]).join(", ")
                    : "Any eligible symbol"}
                </KeyValue>
              </>
            ) : (
              <Notice tone={data.mode === "automation" ? "warn" : "info"}>
                {data.mode === "automation"
                  ? "No active session. Automation cannot place any order until you authorize one."
                  : "Switch to Bounded Automation mode to authorize a paper automation session."}
              </Notice>
            )}
            <div className="broker-actions">
              <Button
                variant="primary"
                onClick={() => setModalOpen(true)}
                disabled={data.mode !== "automation" || engine.emergency_stop || Boolean(engine.active_session)}
                title={data.mode !== "automation" ? "Select Bounded Automation mode first" : engine.active_session ? "Revoke or stop the current session first" : "Authorize a paper session"}
              >
                Authorize session
              </Button>
              <Button
                variant="secondary"
                onClick={() => void tick()}
                loading={busyKey === "tick"}
                disabled={data.mode !== "automation" || !engine.active_session || engine.emergency_stop}
              >
                Run automation tick
              </Button>
              <Button
                variant="danger"
                onClick={() => void stopAutomation()}
                loading={busyKey === "stop"}
                disabled={!engine.active_session}
              >
                <Icon name="stop" size={12} /> Stop automation
              </Button>
            </div>
            <p className="small muted">
              A tick monitors open positions, then scans for entries, only inside an active session. The server also ticks
              active sessions automatically about every 15 seconds. Active sessions are revoked on app restart, mode
              change, broker change, simulator change, expiry or emergency stop. Paper orders only.
            </p>
          </div>
        </Card>

        <Card title="Session history" subtitle={data.sessions.length + " recorded session(s)"}>
          {data.sessions.length === 0 ? (
            <EmptyState title="No automation sessions yet" text="Authorized sessions and their stop reasons appear here." />
          ) : (
            <div className="table-wrap">
              <table>
                <thead><tr><th>#</th><th>Broker</th><th>Status</th><th>Expires</th><th>Stop reason</th><th></th></tr></thead>
                <tbody>
                  {data.sessions.map((s) => (
                    <tr key={s.id}>
                      <td>{s.id}</td>
                      <td>{titleCase(s.broker)}</td>
                      <td><StatusBadge status={s.status} /></td>
                      <td className="nowrap">{timeOnly(s.expires_at)}</td>
                      <td>{s.stop_reason ? titleCase(s.stop_reason) : "-"}</td>
                      <td className="right">
                        {s.status === "active" ? (
                          <Button variant="danger" size="sm" onClick={() => void revoke(s)} loading={busyKey === "revoke-" + s.id}>
                            Revoke
                          </Button>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      <Card
        title="Trade proposals"
        subtitle="AI proposals wait for your decision. Approval re-runs risk checks and creates a simulated paper order."
        actions={<Badge tone={pending.length ? "warn" : "neutral"}>{pending.length + " awaiting approval"}</Badge>}
      >
        <div className="stack">
          {pending.length === 0 ? (
            <EmptyState
              title="No proposals awaiting approval"
              text={analysis ? "Latest analysis: " + (analysis.summary || "no summary") : "Run a scan in Approval Required mode to generate proposals."}
            />
          ) : (
            <div className="decision-list">
              {pending.map((p) => (
                <ProposalCard
                  key={p.id}
                  proposal={p}
                  busy={busyKey === "approve-" + p.id || busyKey === "reject-" + p.id}
                  onApprove={(id) => void approve(id)}
                  onReject={(id) => void reject(id)}
                />
              ))}
            </div>
          )}
          {data.proposals.length > 0 ? (
            <div>
              <h3 style={{ fontSize: 14, marginBottom: 8 }}>Proposal history</h3>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Created</th><th>Symbol</th><th>Side</th><th>Qty</th><th>Price</th><th>Stop</th><th>Target</th><th>Status</th><th>Exit reason</th><th>Reason</th></tr></thead>
                  <tbody>
                    {data.proposals.map((p) => (
                      <tr key={p.id}>
                        <td className="nowrap">{dateTime(p.created_at)}</td>
                        <td><strong>{p.symbol}</strong></td>
                        <td><Badge tone={p.side === "BUY" ? "info" : "warn"}>{p.side}</Badge></td>
                        <td>{p.qty}</td>
                        <td>{num(p.price)}</td>
                        <td>{p.stop_price ? num(p.stop_price) : "-"}</td>
                        <td>{p.target_price ? num(p.target_price) : "-"}</td>
                        <td><StatusBadge status={p.status} /></td>
                        <td>{p.exit_reason ? titleCase(p.exit_reason) : "-"}</td>
                        <td className="small soft">{p.reason || "-"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}
        </div>
      </Card>

      {analysis ? (
        <Card title="Latest analysis snapshot" subtitle={analysis.summary || ""} actions={<Button variant="ghost" size="sm" onClick={() => onNavigate("dashboard")}>Full AI workspace</Button>}>
          <div className="row">
            <StatusBadge status={analysis.status} />
            <Badge tone={analysis.data_fresh ? "good" : "bad"}>{analysis.data_fresh ? "Fresh data" : "Stale data"}</Badge>
            <Badge tone={analysis.market_open ? "good" : "warn"}>{analysis.market_open ? "Market open" : "Market closed"}</Badge>
            <Badge tone="neutral">{analysis.data_source || "no source"}</Badge>
            <Badge tone="neutral">{analysis.eligible_count} eligible</Badge>
            <span className="small muted">{dateTime(analysis.created_at)} IST</span>
          </div>
          {analysis.payload?.global_blocks?.length ? (
            <div className="chip-row" style={{ marginTop: 10 }}>
              {analysis.payload.global_blocks.map((b) => <span className="chip chip-bad" key={b}>{b}</span>)}
            </div>
          ) : null}
        </Card>
      ) : null}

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
