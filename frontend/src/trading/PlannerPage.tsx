import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, errorMessage } from "../services/api";
import { inr, num, signedInr, titleCase } from "../services/format";
import { toNumber } from "../services/forms";
import type { ConfigPayload, PlanEstimate } from "../services/types";
import type { PageProps } from "../pages/pageTypes";
import {
  Badge, Button, Card, ErrorBanner, FormField, KeyValue, LoadingState, Notice, Stat,
} from "../components/ui";
import { Icon } from "../components/Icon";

export function PlannerPage({ onNotify, onNavigate }: PageProps) {
  const [config, setConfig] = useState<ConfigPayload | null>(null);
  const [plan, setPlan] = useState<PlanEstimate | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const [trades, setTrades] = useState("5");
  const [perTrade, setPerTrade] = useState("500");
  const [stopPct, setStopPct] = useState("5");
  const [targetPct, setTargetPct] = useState("3");
  const [winRate, setWinRate] = useState("50");
  const [slippage, setSlippage] = useState("5");
  const [dailyLimit, setDailyLimit] = useState("1000");
  const [simulation, setSimulation] = useState(false);

  function payloadFromInputs(): Record<string, number> | null {
    const body = {
      trades_per_day: toNumber(trades),
      per_trade_inr: toNumber(perTrade),
      stop_loss_pct: toNumber(stopPct),
      take_profit_pct: toNumber(targetPct),
      win_rate_pct: toNumber(winRate),
      slippage_bps: toNumber(slippage),
      daily_loss_limit_inr: toNumber(dailyLimit),
    };
    for (const [key, value] of Object.entries(body)) {
      if (!Number.isFinite(value)) {
        setFormError("All plan inputs must be numbers. Fix: " + key + ".");
        return null;
      }
    }
    return body;
  }

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const cfg = await api.config.get();
      setConfig(cfg);
      const c = cfg.config;
      const nextTrades = String(Math.min(c.max_trades_per_day, 5));
      setTrades(nextTrades);
      setPerTrade(String(c.max_per_slot_inr));
      setStopPct(String(c.stop_loss_pct));
      setTargetPct(String(c.take_profit_pct));
      setDailyLimit(String(c.daily_loss_limit_inr));
      setSimulation(Boolean(c.simulation_mode));
      const estimate = await api.plan.estimate({
        trades_per_day: Number(nextTrades),
        per_trade_inr: c.max_per_slot_inr,
        stop_loss_pct: c.stop_loss_pct,
        take_profit_pct: c.take_profit_pct,
        win_rate_pct: 50,
        slippage_bps: 5,
        daily_loss_limit_inr: c.daily_loss_limit_inr,
      });
      setPlan(estimate);
      setError(null);
      setFormError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function calculate(event?: FormEvent) {
    event?.preventDefault();
    setFormError(null);
    const body = payloadFromInputs();
    if (!body) return;
    setBusy("calc");
    try {
      setPlan(await api.plan.estimate(body));
    } catch (err) {
      setFormError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function savePlan() {
    if (!config) return;
    setFormError(null);
    const body = payloadFromInputs();
    if (!body) return;
    setBusy("save");
    try {
      const res = await api.config.update({
        max_trades_per_day: body.trades_per_day,
        max_orders_per_day: Math.max(config.config.max_orders_per_day, body.trades_per_day * 2),
        max_per_slot_inr: body.per_trade_inr,
        stop_loss_pct: body.stop_loss_pct,
        take_profit_pct: body.take_profit_pct,
        daily_loss_limit_inr: body.daily_loss_limit_inr,
        simulation_mode: simulation,
      });
      onNotify("good", "Plan saved to your strategy (config version " + res.config_version + ").");
      await load(true);
    } catch (err) {
      setFormError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function toggleSimulation(next: boolean) {
    if (!config) return;
    setSimulation(next);
    setBusy("sim");
    try {
      const res = await api.config.update({ simulation_mode: next });
      onNotify(
        next ? "warn" : "good",
        next
          ? "Practice simulator mode is on. Prices are simulated, not live NSE data."
          : "Practice simulator mode is off. Broker market data is used again.",
      );
      setConfig(res);
    } catch (err) {
      setSimulation(!next);
      onNotify("bad", errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  if (loading && !config) {
    return <div className="page"><LoadingState label="Loading your trade planner..." /></div>;
  }
  if (!config) {
    return <div className="page"><ErrorBanner message={error || "Planner is unavailable."} onRetry={() => void load()} /></div>;
  }

  const c = config.config;
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Plan and test your trades</h1>
          <p>
            Set total trades, money per trade, stop loss and expected target. See the best case, expected case and
            worst case before you test automation. Every order stays a simulated paper order.
          </p>
        </div>
        <div className="row">
          <Badge tone="neutral">Paper only</Badge>
          <Badge tone={simulation ? "warn" : "neutral"}>{simulation ? "Simulated market data" : "Broker market data"}</Badge>
        </div>
      </div>

      {error ? <ErrorBanner message={error} onRetry={() => void load()} /> : null}

      <Card
        title="Practice simulator"
        subtitle="Run and test automatic paper trading without a broker connection or NSE market hours."
        actions={<Badge tone={simulation ? "warn" : "neutral"}>{simulation ? "Simulator on" : "Simulator off"}</Badge>}
      >
        <div className="stack">
          <label className="row" style={{ gap: 10, alignItems: "center" }}>
            <input
              type="checkbox"
              checked={simulation}
              disabled={busy !== null}
              onChange={(e) => void toggleSimulation(e.target.checked)}
            />
            <span><strong>Use practice simulator market data</strong></span>
          </label>
          <Notice tone="info">
            Simulator prices are generated for practice only. They are labeled "simulator" everywhere in the app.
            The server risk checks, charges and paper fill simulation still run in full.
          </Notice>
          <ol className="explain-list" style={{ margin: 0, paddingLeft: 18 }}>
            <li>Turn on the simulator and save your plan.</li>
            <li>Open <button type="button" className="link-btn" onClick={() => onNavigate("trading")}>Trading</button> and choose Mode C: Bounded Automation.</li>
            <li>Authorize a session and choose the Simulator broker. Limits such as max loss, max trades and allowed symbols stay in force.</li>
            <li>Press Run scan to see the AI workspace fill, or wait. The server ticks the session about every 15 seconds while it is active.</li>
          </ol>
        </div>
      </Card>

      <div className="split">
        <Card title="Your trade plan" subtitle="These inputs are checked against the Version 3 hard limits on the server.">
          <form className="stack" onSubmit={calculate}>
            <div className="form-grid">
              <FormField label="Total trades for the day" hint={"Allowed 1 to 20. Current saved limit: " + c.max_trades_per_day + "."}>
                <input className="input" type="number" min={1} max={20} step={1} value={trades} onChange={(e) => setTrades(e.target.value)} required />
              </FormField>
              <FormField label="Money per trade (INR)" hint={"Allowed 25 to " + c.max_per_slot_inr + " INR including charges."}>
                <input className="input" type="number" min={25} max={c.max_per_slot_inr} step={5} value={perTrade} onChange={(e) => setPerTrade(e.target.value)} required />
              </FormField>
              <FormField label="Stop loss per trade (%)" hint={"Allowed 0.5 to 20 percent. Max loss per trade."}>
                <input className="input" type="number" min={0.5} max={20} step={0.5} value={stopPct} onChange={(e) => setStopPct(e.target.value)} required />
              </FormField>
              <FormField label="Take profit per trade (%)" hint="Allowed 0.5 to 25 percent. Expected gain per trade.">
                <input className="input" type="number" min={0.5} max={25} step={0.25} value={targetPct} onChange={(e) => setTargetPct(e.target.value)} required />
              </FormField>
              <FormField label="Maximum loss for the day (INR)" hint={"Allowed 1 to " + c.daily_loss_limit_inr + " INR. New entries stop when reached."}>
                <input className="input" type="number" min={1} max={c.daily_loss_limit_inr} step="any" value={dailyLimit} onChange={(e) => setDailyLimit(e.target.value)} required />
              </FormField>
              <FormField label="Assumed win rate (%)" hint="Advanced: share of trades that reach the target.">
                <input className="input" type="number" min={0} max={100} step={5} value={winRate} onChange={(e) => setWinRate(e.target.value)} required />
              </FormField>
              <FormField label="Assumed slippage (basis points)" hint="Advanced: 1 bp is 0.01 percent. Default 5.">
                <input className="input" type="number" min={0} max={100} step={1} value={slippage} onChange={(e) => setSlippage(e.target.value)} required />
              </FormField>
            </div>
            <ErrorBanner message={formError} />
            <div className="row">
              <Button type="submit" variant="secondary" loading={busy === "calc"}>
                <Icon name="target" size={14} /> Calculate plan
              </Button>
              <Button type="button" variant="primary" onClick={() => void savePlan()} loading={busy === "save"} disabled={busy !== null}>
                Save plan to my strategy
              </Button>
            </div>
            <p className="small muted">
              Saving updates your strategy limits and also saves the simulator switch. Your total capital is {inr(c.max_capital_inr)}.
              Change total capital in Settings.
            </p>
          </form>
        </Card>

        <Card title="Key facts" subtitle="Rules that stay fixed in this platform">
          <div className="stack">
            <KeyValue label="Total capital">{inr(c.max_capital_inr)}</KeyValue>
            <KeyValue label="Max per slot (per trade)">{inr(c.max_per_slot_inr)}</KeyValue>
            <KeyValue label="Max slots open at once">{String(c.max_slots)}</KeyValue>
            <KeyValue label="Max trades per day">{String(c.max_trades_per_day)}</KeyValue>
            <KeyValue label="Daily loss limit">{inr(c.daily_loss_limit_inr)}</KeyValue>
            <KeyValue label="Kill switch equity floor">{inr(c.kill_switch_equity_inr)}</KeyValue>
            <KeyValue label="Max stop loss">{c.stop_loss_pct}%</KeyValue>
            <KeyValue label="Take profit">{c.take_profit_pct}%</KeyValue>
            <div className="chip-row">
              <Badge tone="good">No leverage</Badge>
              <Badge tone="good">No F&O</Badge>
              <Badge tone="good">No short selling</Badge>
              <Badge tone="neutral">Paper fills simulated</Badge>
            </div>
          </div>
        </Card>
      </div>

      {plan ? (
        <>
          {!plan.per_trade.meets_min_reward_risk ? (
            <Notice tone="warn">
              This plan fails the strategy reward-to-risk filter. Reward-to-risk after charges is {num(plan.per_trade.reward_risk_after_charges)}, below your configured minimum of {num(plan.inputs.min_reward_risk)}. The engine will block these entries unless the target is higher or the stop is tighter.
            </Notice>
          ) : null}
          <div className="stats-grid">
            {plan.scenarios.map((s) => (
              <Stat
                key={s.key}
                label={s.label}
                value={signedInr(s.net_pnl_inr)}
                tone={s.net_pnl_inr > 0 ? "good" : s.net_pnl_inr < 0 ? "bad" : undefined}
                sub={s.return_on_capital_pct.toFixed(2) + "% on capital. Est. charges " + inr(s.estimated_charges_inr) + ". Ending equity " + inr(s.ending_equity_inr) + "."}
              />
            ))}
          </div>

          <div className="split">
            <Card title="For each trade" subtitle={"Budget " + inr(plan.per_trade.budget_inr) + " per trade"} actions={<Badge tone="info">{plan.inputs.trades_per_day} trade(s) planned</Badge>}>
              <ul className="rule-list">
                <li><span>Money invested in shares</span><span>{inr(plan.per_trade.invest_value_inr)}</span></li>
                <li><span>Estimated buy charges</span><span>{inr(plan.per_trade.estimated_buy_charges_inr)}</span></li>
                <li><span>Reserved exit charges at stop</span><span>{inr(plan.per_trade.reserved_exit_charges_inr)}</span></li>
                <li><span><strong>Total reserved including charges</strong></span><span><strong>{inr(plan.per_trade.total_outlay_inr)}</strong></span></li>
                <li><span>Estimated charges if target hits</span><span>{inr(plan.per_trade.estimated_charges_if_target_inr)}</span></li>
                <li><span>Estimated charges if stop hits</span><span>{inr(plan.per_trade.estimated_charges_if_stop_inr)}</span></li>
                <li><span>Gain if target hits (gross)</span><span>{inr(plan.per_trade.gross_profit_if_target_inr)}</span></li>
                <li><span>Profit if target hits (net)</span><span>{inr(plan.per_trade.net_profit_if_target_inr)}</span></li>
                <li><span><strong>Maximum loss per trade (net)</strong></span><span><strong>{inr(plan.per_trade.net_loss_if_stop_inr)}</strong></span></li>
                <li><span>Reward / risk after charges</span><span>{num(plan.per_trade.reward_risk_after_charges)} {plan.per_trade.meets_min_reward_risk ? "" : "(below minimum " + num(plan.inputs.min_reward_risk) + ")"}</span></li>
                <li><span>Max loss as share of capital</span><span>{num(plan.per_trade.max_loss_pct_of_capital)}%</span></li>
              </ul>
            </Card>

            <Card title="For the full plan" subtitle={"Total trades: " + plan.totals.trades} actions={<Badge tone={plan.totals.capital_covers_one_batch ? "good" : "warn"}>{plan.totals.capital_covers_one_batch ? "Fits total capital" : "Above cash if all run at once"}</Badge>}>
              <ul className="rule-list">
                <li><span>Total trade value across all trades</span><span>{inr(plan.totals.total_trade_value_inr)}</span></li>
                <li><span>Total money set aside (with charges)</span><span>{inr(plan.totals.total_outlay_inr)}</span></li>
                <li><span>Planned budget before charges</span><span>{inr(plan.totals.total_budget_inr)}</span></li>
                <li><span>Estimated charges, best case</span><span>{inr(plan.totals.estimated_charges_best_inr)}</span></li>
                <li><span>Estimated charges, worst case</span><span>{inr(plan.totals.estimated_charges_worst_inr)}</span></li>
                <li><span>Best case profit</span><span>{inr(plan.totals.best_case_profit_inr)}</span></li>
                <li><span>Expected profit at assumed win rate</span><span>{signedInr(plan.totals.expected_profit_inr)}</span></li>
                <li><span>Loss if every trade hits stop</span><span>{inr(plan.totals.max_loss_if_all_stops_inr)}</span></li>
                <li><span><strong>Maximum loss allowed today</strong></span><span><strong>{inr(plan.totals.max_loss_allowed_today_inr)}</strong></span></li>
                <li><span>Kill switch equity floor</span><span>{inr(plan.totals.kill_switch_equity_floor_inr)}</span></li>
              </ul>
            </Card>
          </div>

          <Card title="Assumptions and limits" subtitle="Estimates only. Not financial advice.">
            <div className="stack">
              <div className="chip-row">
                <span className="chip">Stop {num(plan.inputs.stop_loss_pct)}%</span>
                <span className="chip">Target {num(plan.inputs.take_profit_pct)}%</span>
                <span className="chip">Win rate {num(plan.inputs.win_rate_pct)}%</span>
                <span className="chip">Slippage {num(plan.inputs.slippage_bps)} bps</span>
                <span className="chip">Capital {inr(plan.inputs.capital_inr)}</span>
              </div>
              <ul className="explain-list">
                {plan.notes.map((line, idx) => <li key={idx}>{line}</li>)}
              </ul>
              <div className="row">
                <Badge tone="neutral">{titleCase("estimated") + " charges"}</Badge>
                <Button variant="ghost" size="sm" onClick={() => onNavigate("trading")}>Go to trading controls</Button>
              </div>
            </div>
          </Card>
        </>
      ) : null}
    </div>
  );
}
