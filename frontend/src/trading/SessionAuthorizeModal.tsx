import { useEffect, useState, type FormEvent } from "react";
import { api, errorMessage } from "../services/api";
import { fmtNumberInput } from "../services/forms";
import type { BrokersResponse, ConfigPayload, TradingSession } from "../services/types";
import { Button, ErrorBanner, FormField, LoadingState, Modal, Notice } from "../components/ui";

export function SessionAuthorizeModal({
  open,
  onClose,
  onAuthorized,
  defaultBroker,
  onNotify,
}: {
  open: boolean;
  onClose: () => void;
  onAuthorized: (session: TradingSession) => void;
  defaultBroker?: string | null;
  onNotify: (tone: "good" | "warn" | "bad" | "info", text: string) => void;
}) {
  const [config, setConfig] = useState<ConfigPayload | null>(null);
  const [brokers, setBrokers] = useState<BrokersResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [typedYes, setTypedYes] = useState("");
  const [broker, setBroker] = useState("");
  const [duration, setDuration] = useState("30");
  const [maxCapital, setMaxCapital] = useState("");
  const [maxLoss, setMaxLoss] = useState("");
  const [maxTrades, setMaxTrades] = useState("");
  const [symbols, setSymbols] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setTypedYes("");
    setError(null);
    setLoadError(null);
    setLoading(true);
    Promise.all([api.config.get(), api.brokers.list()])
      .then(([cfg, brk]) => {
        setConfig(cfg);
        setBrokers(brk);
        const connected = brk.brokers.filter((b) => b.supported && b.connected);
        if (cfg.config.simulation_mode) {
          setBroker("simulator");
        } else {
          const preferred = [defaultBroker, brk.selected_broker, connected[0]?.key].find(
            (key) => key && connected.some((b) => b.key === key),
          );
          setBroker(preferred || connected[0]?.key || "");
        }
        setDuration("30");
        setMaxCapital(fmtNumberInput(cfg.config.max_capital_inr));
        setMaxLoss(fmtNumberInput(cfg.config.daily_loss_limit_inr));
        setMaxTrades(String(cfg.config.max_trades_per_day));
        setSymbols("");
      })
      .catch((err) => setLoadError(errorMessage(err)))
      .finally(() => setLoading(false));
  }, [open, defaultBroker]);

  const connectedBrokers = (brokers?.brokers || []).filter((b) => b.supported && b.connected);
  const simulationMode = Boolean(config?.config.simulation_mode);
  const brokerOptions: { key: string; label: string }[] = [
    ...(simulationMode ? [{ key: "simulator", label: "Simulator (practice data)" }] : []),
    ...connectedBrokers.map((b) => ({ key: b.key, label: b.name + " (" + (b.account_ref || "verified account") + ")" })),
  ];

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    const durationNum = Number(duration);
    if (typedYes.trim().toLowerCase() !== "yes") {
      setError("Type yes exactly to authorize this session.");
      return;
    }
    if (!broker) {
      setError("Connect and select a broker first.");
      return;
    }
    setBusy(true);
    try {
      const payload: Record<string, unknown> = {
        typed_yes: typedYes.trim(),
        broker,
        duration_minutes: durationNum,
        max_trades_per_day: Number(maxTrades),
        symbols: symbols
          .split(",")
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean),
      };
      if (maxCapital) payload.max_capital_inr = Number(maxCapital);
      if (maxLoss) payload.max_loss_inr = Number(maxLoss);
      const res = await api.trading.authorizeSession(payload);
      onNotify("good", "Bounded paper automation authorized until " + new Date(res.session.expires_at).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour12: false }) + " IST.");
      onAuthorized(res.session);
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      title="Authorize bounded paper automation"
      onClose={onClose}
      tone="warn"
      wide
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button variant="danger" type="submit" form="session-form" loading={busy} disabled={loading || !config}>
            Authorize session
          </Button>
        </>
      }
    >
      <Notice tone="warn">
        This session places <strong>paper orders only</strong>. Live execution stays disabled. The session expires
        automatically, can be revoked at any time and is disarmed on server restart.
      </Notice>
      {loading ? <LoadingState label="Loading limits and brokers..." /> : null}
      <ErrorBanner message={loadError} />
      {config && brokers ? (
        <form id="session-form" className="stack" onSubmit={submit}>
          {brokerOptions.length === 0 ? (
            <Notice tone="bad">
              No connected broker is available. Connect Groww or Angel One in Broker Connections, or turn on the
              practice simulator in Plan and test.
            </Notice>
          ) : null}
          <FormField label="Broker for this session" hint={simulationMode ? "Practice simulator mode is on. Session orders use simulated market data and paper fills." : undefined}>
            <select className="select" value={broker} onChange={(e) => setBroker(e.target.value)}>
              {brokerOptions.length === 0 ? <option value="">No connected broker</option> : null}
              {brokerOptions.map((b) => (
                <option key={b.key} value={b.key}>{b.label}</option>
              ))}
            </select>
          </FormField>
          <div className="form-grid">
            <FormField label="Duration (minutes)" hint="5 to 240. The session also closes with the NSE session.">
              <input
                className="input"
                type="number"
                min={5}
                max={240}
                value={duration}
                onChange={(e) => setDuration(e.target.value)}
                required
              />
            </FormField>
            <FormField label="Maximum trades" hint={"At most your configured limit of " + config.config.max_trades_per_day + "."}>
              <input
                className="input"
                type="number"
                min={1}
                max={config.config.max_trades_per_day}
                value={maxTrades}
                onChange={(e) => setMaxTrades(e.target.value)}
                required
              />
            </FormField>
            <FormField label="Maximum capital (INR)" hint={"At most " + config.config.max_capital_inr + "."}>
              <input
                className="input"
                type="number"
                min={1}
                max={config.config.max_capital_inr}
                step="0.01"
                value={maxCapital}
                onChange={(e) => setMaxCapital(e.target.value)}
                required
              />
            </FormField>
            <FormField label="Maximum loss (INR)" hint={"At most " + config.config.daily_loss_limit_inr + "."}>
              <input
                className="input"
                type="number"
                min={1}
                max={config.config.daily_loss_limit_inr}
                step="0.01"
                value={maxLoss}
                onChange={(e) => setMaxLoss(e.target.value)}
                required
              />
            </FormField>
          </div>
          <FormField label="Allowed symbols (optional)" hint="Comma separated NSE symbols. Leave empty to allow any eligible symbol in the scan universe.">
            <input
              className="input"
              value={symbols}
              onChange={(e) => setSymbols(e.target.value)}
              placeholder="RELIANCE, TCS, HDFCBANK"
            />
          </FormField>
          <FormField label="Type yes to authorize" hint="Explicit confirmation is required for every session. It is never remembered.">
            <input
              className="input"
              value={typedYes}
              onChange={(e) => setTypedYes(e.target.value)}
              placeholder="yes"
              autoComplete="off"
              required
            />
          </FormField>
          <ErrorBanner message={error} />
        </form>
      ) : null}
    </Modal>
  );
}
