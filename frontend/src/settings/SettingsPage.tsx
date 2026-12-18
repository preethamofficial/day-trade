import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { api, errorMessage } from "../services/api";
import { fmtNumberInput, toNumber } from "../services/forms";
import { dateTime, inr, num, titleCase } from "../services/format";
import type { AuditItem, ConfigAuditItem, ConfigPayload, User } from "../services/types";
import type { PageProps } from "../pages/pageTypes";
import {
  Badge, Button, Card, EmptyState, ErrorBanner, FormField, KeyValue, LoadingState, Notice, Stat, StatusBadge,
} from "../components/ui";
import { Icon } from "../components/Icon";

const NUMERIC_FIELDS: { key: string; label: string; step?: string }[] = [
  { key: "max_capital_inr", label: "Total capital (INR)", step: "100" },
  { key: "max_slots", label: "Maximum slots", step: "1" },
  { key: "max_per_slot_inr", label: "Maximum per slot (INR)", step: "5" },
  { key: "max_trades_per_day", label: "Maximum trades per day", step: "1" },
  { key: "max_orders_per_day", label: "Maximum orders per day", step: "1" },
  { key: "stop_loss_pct", label: "Maximum stop loss (%)", step: "0.5" },
  { key: "take_profit_pct", label: "Take profit (%)", step: "0.25" },
  { key: "daily_loss_limit_inr", label: "Daily loss limit (INR)", step: "50" },
  { key: "max_drawdown_pct", label: "Maximum drawdown (%)", step: "0.5" },
  { key: "max_exposure_inr", label: "Maximum exposure (INR)", step: "100" },
  { key: "max_holding_minutes", label: "Maximum holding minutes", step: "1" },
  { key: "min_reward_risk", label: "Minimum reward / risk", step: "0.1" },
];

const TIME_FIELDS = ["trading_start", "trading_end", "no_new_entries_after"];

export function SettingsPage({ onNotify, user, onUserUpdated }: { onNotify: PageProps["onNotify"]; user: User; onUserUpdated: (user: User) => void }) {
  const [data, setData] = useState<ConfigPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const [name, setName] = useState(user.name);
  const [profileError, setProfileError] = useState<string | null>(null);

  const [mode, setMode] = useState("analysis");
  const [selectedBroker, setSelectedBroker] = useState<string | null>(null);
  const [simulationMode, setSimulationMode] = useState(false);
  const [values, setValues] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [configAudit, setConfigAudit] = useState<ConfigAuditItem[]>([]);
  const [accountAudit, setAccountAudit] = useState<AuditItem[]>([]);
  const [auditFilter, setAuditFilter] = useState("");

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [cfg, ca, aa] = await Promise.all([
        api.config.get(),
        api.config.audit(),
        api.audit.get(),
      ]);
      setData(cfg);
      setMode(cfg.mode);
      setSelectedBroker(cfg.selected_broker);
      setSimulationMode(Boolean(cfg.config.simulation_mode));
      const next: Record<string, string> = {};
      for (const field of NUMERIC_FIELDS) {
        next[field.key] = fmtNumberInput((cfg.config as unknown as Record<string, unknown>)[field.key] as string | number | null | undefined);
      }
      for (const key of TIME_FIELDS) {
        next[key] = String((cfg.config as unknown as Record<string, unknown>)[key] ?? "");
      }
      next.trading_style = String(cfg.config.trading_style);
      setValues(next);
      setConfigAudit(ca.items);
      setAccountAudit(aa.audit);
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

  useEffect(() => {
    setName(user.name);
  }, [user.name]);

  const killSwitchPreview = useMemo(() => {
    const cap = toNumber(values.max_capital_inr || "0");
    const dd = toNumber(values.max_drawdown_pct || "0");
    if (!Number.isFinite(cap) || !Number.isFinite(dd)) return null;
    return Math.round(cap * (1 - dd / 100) * 100) / 100;
  }, [values.max_capital_inr, values.max_drawdown_pct]);

  async function saveProfile(event: FormEvent) {
    event.preventDefault();
    setProfileError(null);
    if (name.trim().length < 2) {
      setProfileError("Enter a name with at least 2 characters.");
      return;
    }
    setBusy("profile");
    try {
      const res = await api.auth.updateProfile(name.trim());
      onUserUpdated(res.user);
      onNotify("good", "Profile updated.");
    } catch (err) {
      setProfileError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function saveConfig(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    const body: Record<string, unknown> = { mode, selected_broker: selectedBroker, simulation_mode: simulationMode };
    for (const field of NUMERIC_FIELDS) {
      body[field.key] = toNumber(values[field.key]);
    }
    for (const key of TIME_FIELDS) {
      body[key] = values[key];
    }
    body.trading_style = values.trading_style;
    setBusy("config");
    try {
      const res = await api.config.update(body);
      setData(res);
      onNotify(res.changed ? "good" : "info", res.changed ? "Configuration updated (version " + res.config_version + ")." : "No configuration changes detected.");
      await load(true);
    } catch (err) {
      setFormError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  const filteredAudit = useMemo(() => {
    const q = auditFilter.trim().toLowerCase();
    if (!q) return accountAudit;
    return accountAudit.filter((item) =>
      [item.action, item.entity_type || "", item.entity_id || "", JSON.stringify(item.details || {})].join(" ").toLowerCase().includes(q),
    );
  }, [accountAudit, auditFilter]);

  if (loading && !data) {
    return <div className="page"><LoadingState label="Loading settings..." /></div>;
  }
  if (!data) {
    return <div className="page"><ErrorBanner message={error || "Settings are unavailable."} onRetry={() => void load()} /></div>;
  }

  const hard = data.hard_limits || {};

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Settings and audit</h1>
          <p>Update your profile, risk configuration and operating mode. The server validates every change against the Version 3 policy and writes an audit trail.</p>
        </div>
        <Button variant="secondary" onClick={() => void load()} loading={busy === "reload"}>
          <Icon name="refresh" size={14} /> Reload
        </Button>
      </div>
      {error ? <ErrorBanner message={error} onRetry={() => void load()} /> : null}

      <div className="split">
        <Card title="Profile" subtitle="Your account name">
          <form className="stack" onSubmit={saveProfile}>
            <FormField label="Full name">
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} />
            </FormField>
            <FormField label="Email">
              <input className="input" value={user.email} disabled />
            </FormField>
            <ErrorBanner message={profileError} />
            <div className="row">
              <Button type="submit" variant="primary" loading={busy === "profile"}>Save profile</Button>
            </div>
          </form>
        </Card>

        <Card title="Operating mode and broker" subtitle={"Configuration version " + data.config_version}>
          <div className="stack">
            <FormField label="Mode">
              <select className="select" value={mode} onChange={(e) => setMode(e.target.value)}>
                {data.supported_modes.map((m) => <option key={m} value={m}>{titleCase(m)}</option>)}
              </select>
            </FormField>
            <FormField label="Selected broker">
              <select className="select" value={selectedBroker || ""} onChange={(e) => setSelectedBroker(e.target.value || null)}>
                <option value="">None</option>
                <option value="groww">Groww</option>
                <option value="angel_one">Angel One</option>
              </select>
            </FormField>
            <label className="row" style={{ gap: 8, alignItems: "center" }}>
              <input type="checkbox" checked={simulationMode} onChange={(e) => setSimulationMode(e.target.checked)} />
              <span>Practice simulator market data (paper testing only, not live prices)</span>
            </label>
            <p className="small muted">Switching away from Bounded Automation revokes active sessions. Changing the broker or the simulator switch revokes sessions too.</p>
          </div>
        </Card>
      </div>

      <Card title="Risk configuration" subtitle="Stricter values are allowed. The backend rejects values above the Version 3 hard limits." actions={<Badge tone="neutral">Paper only</Badge>}>
        <form className="stack" onSubmit={saveConfig}>
          <div className="form-grid">
            {NUMERIC_FIELDS.map((field) => {
              const limit = hard[field.key] as { min?: number; max?: number; step?: number } | undefined;
              return (
                <FormField
                  key={field.key}
                  label={field.label}
                  hint={limit ? "Allowed: " + (limit.min ?? "-") + " to " + (limit.max ?? "-") + (limit.step ? ", step " + limit.step : "") : undefined}
                >
                  <input
                    className="input"
                    type="number"
                    step={field.step || "any"}
                    min={limit?.min}
                    max={limit?.max}
                    value={values[field.key] || ""}
                    onChange={(e) => setValues((prev) => ({ ...prev, [field.key]: e.target.value }))}
                  />
                </FormField>
              );
            })}
            {TIME_FIELDS.map((key) => (
              <FormField key={key} label={titleCase(key)} hint="HH:MM, NSE session hours only">
                <input
                  className="input"
                  value={values[key] || ""}
                  onChange={(e) => setValues((prev) => ({ ...prev, [key]: e.target.value }))}
                  placeholder="09:30"
                />
              </FormField>
            ))}
            <FormField label="Trading style" hint="Only intraday breakout is supported">
              <select className="select" value={values.trading_style || "intraday_breakout"} onChange={(e) => setValues((prev) => ({ ...prev, trading_style: e.target.value }))}>
                {data.supported_styles.map((s) => <option key={s} value={s}>{titleCase(s)}</option>)}
              </select>
            </FormField>
          </div>

          <div className="split">
            <div>
              <h3 style={{ fontSize: 13, marginBottom: 6 }}>Derived kill switch preview</h3>
              <p className="soft">
                {killSwitchPreview !== null ? inr(killSwitchPreview) : "-"} (capital x (1 - drawdown %)).
                Must stay at or above {inr(Number(hard.kill_switch_equity_floor_inr || 4000))}.
              </p>
            </div>
            <div>
              <h3 style={{ fontSize: 13, marginBottom: 6 }}>Forbidden by policy (read only)</h3>
              <div className="chip-row">
                <Badge tone="good">No leverage</Badge>
                <Badge tone="good">No F&O</Badge>
                <Badge tone="good">No short selling</Badge>
                <Badge tone="good">No options</Badge>
                <Badge tone="good">No margin</Badge>
                <Badge tone="neutral">Paper only</Badge>
              </div>
            </div>
          </div>

          <ErrorBanner message={formError} />
          <div className="row">
            <Button type="submit" variant="primary" loading={busy === "config"}>Save configuration</Button>
          </div>
        </form>
      </Card>

      <Card title="Configuration audit" subtitle={configAudit.length + " recorded change(s)"}>
        {configAudit.length === 0 ? (
          <EmptyState title="No configuration changes recorded yet" />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Version</th><th>Changed at</th><th>Changed by</th><th>Summary</th></tr></thead>
              <tbody>
                {configAudit.map((item) => (
                  <tr key={item.id}>
                    <td>#{item.version}</td>
                    <td className="nowrap">{dateTime(item.changed_at)}</td>
                    <td>{item.changed_by}</td>
                    <td className="small soft">{(item.summary || []).join("; ") || "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Account audit log" subtitle={filteredAudit.length + " of " + accountAudit.length + " event(s)"}>
        <div className="row" style={{ marginBottom: 10 }}>
          <input className="input" style={{ maxWidth: 260 }} placeholder="Filter action, entity or details" value={auditFilter} onChange={(e) => setAuditFilter(e.target.value)} />
        </div>
        {filteredAudit.length === 0 ? (
          <EmptyState title="No audit events match" />
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Time</th><th>Action</th><th>Entity</th><th>Details</th><th>IP</th></tr></thead>
              <tbody>
                {filteredAudit.map((item) => (
                  <tr key={item.id}>
                    <td className="nowrap">{dateTime(item.created_at)}</td>
                    <td><Badge tone="neutral">{item.action}</Badge></td>
                    <td className="small">{item.entity_type ? item.entity_type + (item.entity_id ? " #" + item.entity_id : "") : "-"}</td>
                    <td className="small soft">{JSON.stringify(item.details || {})}</td>
                    <td className="small muted">{item.ip_address || "-"}</td>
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
