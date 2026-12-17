import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, errorMessage } from "../services/api";
import { dateTime, titleCase } from "../services/format";
import type { BrokerAccount, BrokerCard, BrokersResponse } from "../services/types";
import type { PageProps } from "../pages/pageTypes";
import {
  Badge, Button, Card, EmptyState, ErrorBanner, KeyValue, LoadingState, Modal, Notice, StatusBadge,
} from "../components/ui";
import { Icon } from "../components/Icon";

function RecordTable({ rows, emptyText }: { rows: unknown[]; emptyText: string }) {
  if (!Array.isArray(rows) || rows.length === 0) return <EmptyState title={emptyText} />;
  const objects = rows.filter((r) => r && typeof r === "object") as Record<string, unknown>[];
  if (objects.length === 0) {
    return <pre className="mono">{JSON.stringify(rows, null, 2)}</pre>;
  }
  const columns = Array.from(new Set(objects.flatMap((row) => Object.keys(row)))).slice(0, 9);
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>{columns.map((c) => <th key={c}>{titleCase(c)}</th>)}</tr>
        </thead>
        <tbody>
          {objects.map((row, idx) => (
            <tr key={idx}>
              {columns.map((c) => (
                <td key={c}>
                  {row[c] === null || row[c] === undefined
                    ? "-"
                    : typeof row[c] === "object"
                      ? JSON.stringify(row[c])
                      : String(row[c])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AccountSnapshot({ account, onClose }: { account: BrokerAccount; onClose: () => void }) {
  const profile = account.profile || {};
  return (
    <Card
      title={"Broker account snapshot: " + titleCase(account.broker)}
      subtitle={account.source + " | fetched " + dateTime(account.fetched_at) + " IST"}
      tone="good"
      actions={<Button variant="ghost" size="sm" onClick={onClose}>Close</Button>}
    >
      <div className="stack">
        <div className="split">
          <div>
            <h3 style={{ fontSize: 13, marginBottom: 6 }}>Profile</h3>
            {Object.entries(profile).map(([k, v]) => (
              <KeyValue key={k} label={titleCase(k)}>
                {v === null || v === undefined || v === "" ? "-" : typeof v === "object" ? JSON.stringify(v) : String(v)}
              </KeyValue>
            ))}
          </div>
          <div>
            <h3 style={{ fontSize: 13, marginBottom: 6 }}>Margins</h3>
            {Object.keys(account.margins || {}).length === 0 ? (
              <EmptyState title="No margin data returned" />
            ) : (
              Object.entries(account.margins || {}).map(([k, v]) => (
                <KeyValue key={k} label={titleCase(k)}>
                  {v === null || v === undefined ? "-" : typeof v === "object" ? JSON.stringify(v) : String(v)}
                </KeyValue>
              ))
            )}
          </div>
        </div>
        <div>
          <h3 style={{ fontSize: 13, marginBottom: 6 }}>Holdings ({Array.isArray(account.holdings) ? account.holdings.length : 0})</h3>
          <RecordTable rows={account.holdings} emptyText="No holdings returned by the broker" />
        </div>
        <div>
          <h3 style={{ fontSize: 13, marginBottom: 6 }}>Positions ({Array.isArray(account.positions) ? account.positions.length : 0})</h3>
          <RecordTable rows={account.positions} emptyText="No broker positions returned" />
        </div>
        <p className="small muted">
          This is a read-only broker API snapshot and does not change paper positions. Broker holdings and positions are
          separate from the platform paper account.
        </p>
      </div>
    </Card>
  );
}

export function BrokerConnectionsPage({ onNotify }: PageProps) {
  const [data, setData] = useState<BrokersResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [growwToken, setGrowwToken] = useState("");
  const [growwError, setGrowwError] = useState<string | null>(null);
  const [account, setAccount] = useState<BrokerAccount | null>(null);
  const [confirmDisconnect, setConfirmDisconnect] = useState<BrokerCard | null>(null);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      setData(await api.brokers.list());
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

  async function connectGroww(event: FormEvent) {
    event.preventDefault();
    setGrowwError(null);
    const token = growwToken.trim();
    if (!token) {
      setGrowwError("Paste a Groww access token generated on the official Groww Trading APIs page.");
      return;
    }
    setBusyKey("connect-groww");
    try {
      const res = await api.brokers.connectGroww(token);
      setGrowwToken("");
      onNotify("good", res.message);
      await load(true);
    } catch (err) {
      setGrowwError(errorMessage(err));
      onNotify("bad", errorMessage(err));
      await load(true);
    } finally {
      setBusyKey(null);
    }
  }

  async function connectAngel() {
    setBusyKey("connect-angel");
    try {
      const res = await api.brokers.angelAuthorize();
      window.location.assign(res.authorize_url);
    } catch (err) {
      onNotify("bad", errorMessage(err));
      setBusyKey(null);
    }
  }

  async function refreshBroker(card: BrokerCard) {
    setBusyKey("refresh-" + card.key);
    try {
      const res = await api.brokers.refresh(card.key);
      onNotify("good", res.message);
      await load(true);
    } catch (err) {
      onNotify("bad", errorMessage(err));
      await load(true);
    } finally {
      setBusyKey(null);
    }
  }

  async function fetchAccount(card: BrokerCard) {
    setBusyKey("account-" + card.key);
    try {
      const res = await api.brokers.account(card.key);
      setAccount(res);
      onNotify("good", card.name + " account snapshot loaded from the official read-only API.");
    } catch (err) {
      onNotify("bad", errorMessage(err));
      await load(true);
    } finally {
      setBusyKey(null);
    }
  }

  async function disconnectBroker() {
    if (!confirmDisconnect) return;
    const card = confirmDisconnect;
    setBusyKey("disconnect-" + card.key);
    try {
      const res = await api.brokers.disconnect(card.key);
      onNotify("info", card.name + ": " + res.note);
      if (account?.broker === card.key) setAccount(null);
      setConfirmDisconnect(null);
      await load(true);
    } catch (err) {
      onNotify("bad", errorMessage(err));
    } finally {
      setBusyKey(null);
    }
  }

  if (loading && !data) {
    return <div className="page"><LoadingState label="Loading broker connections..." /></div>;
  }
  if (!data) {
    return <div className="page"><ErrorBanner message={error || "Broker data is unavailable."} onRetry={() => void load()} /></div>;
  }

  const supported = data.brokers.filter((b) => b.supported);
  const future = data.brokers.filter((b) => !b.supported);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Broker connections</h1>
          <p>
            Connect through official broker APIs only. This platform never asks for your broker password, PIN or TOTP.
            Tokens are encrypted on the server and never returned to the browser.
          </p>
        </div>
        <Button variant="secondary" onClick={() => void load()} loading={busyKey === "reload"}>
          <Icon name="refresh" size={14} /> Reload
        </Button>
      </div>
      {error ? <ErrorBanner message={error} onRetry={() => void load()} /> : null}
      <Notice tone="info">
        <span><strong>Live order status:</strong> {data.live_status_note}</span>
      </Notice>

      <div className="broker-grid">
        {supported.map((card) => {
          const status = String(card.status || "disconnected");
          const connected = Boolean(card.connected);
          const isGroww = card.key === "groww";
          const apiAvailable = card.api_available !== false;
          return (
            <Card
              key={card.key}
              title={
                <span className="row" style={{ gap: 10 }}>
                  <span className="broker-logo">{isGroww ? "G" : "A1"}</span>
                  <span>
                    {card.name}
                    <span className="card-subtitle" style={{ display: "block", fontWeight: 400 }}>
                      {isGroww ? "Official Trade API, daily manual access token" : "Official SmartAPI, publisher login redirect"}
                    </span>
                  </span>
                </span>
              }
              actions={<StatusBadge status={status} />}
              tone={status === "error" || status === "token_expired" ? "warn" : connected ? "good" : undefined}
            >
              <div className="stack">
                <div className="broker-meta">
                  <KeyValue label="API availability">
                    <Badge tone={apiAvailable ? "good" : "bad"}>{apiAvailable ? "Available" : "Not configured"}</Badge>
                  </KeyValue>
                  <KeyValue label="Live order submission">
                    <Badge tone="neutral">{titleCase(String(card.live_order_submission || "disabled"))}</Badge>
                  </KeyValue>
                  <KeyValue label="Account verified">
                    <Badge tone={card.account_verified ? "good" : "neutral"}>{card.account_verified ? "Yes" : "No"}</Badge>
                  </KeyValue>
                  {card.account_ref ? <KeyValue label="Account reference">{String(card.account_ref)}</KeyValue> : null}
                  {card.display_name ? <KeyValue label="Account name">{String(card.display_name)}</KeyValue> : null}
                  {card.last_verified_at ? <KeyValue label="Last verified">{dateTime(String(card.last_verified_at))} IST</KeyValue> : null}
                  {card.last_sync_at ? <KeyValue label="Last sync">{dateTime(String(card.last_sync_at))} IST</KeyValue> : null}
                  {card.token_expires_at ? <KeyValue label="Token expiry">{dateTime(String(card.token_expires_at))} IST</KeyValue> : null}
                  {isGroww && card.token_expiry ? <KeyValue label="Token lifetime">{String(card.token_expiry)}</KeyValue> : null}
                  {!isGroww && card.token_expiry ? <KeyValue label="Token lifetime">{String(card.token_expiry)}</KeyValue> : null}
                  {card.static_ip_required ? (
                    <KeyValue label="Static IP for orders">
                      <Badge tone={card.static_ip_registered ? "good" : "warn"}>
                        {card.static_ip_registered ? "Registered on server" : "Not registered"}
                      </Badge>
                    </KeyValue>
                  ) : null}
                </div>
                {card.reason ? <p className="small soft">{String(card.reason)}</p> : null}
                {card.static_ip_note ? <p className="small muted">{String(card.static_ip_note)}</p> : null}
                {card.last_error ? <Notice tone="bad"><strong>Last error:</strong> {String(card.last_error)}</Notice> : null}

                {isGroww && !connected ? (
                  <form className="stack" onSubmit={connectGroww}>
                    <label className="form-field">
                      <span className="form-label">Groww daily access token</span>
                      <input
                        className="input"
                        type="password"
                        value={growwToken}
                        onChange={(e) => setGrowwToken(e.target.value)}
                        placeholder="Paste token from the Groww Trading APIs page"
                        autoComplete="off"
                        spellCheck={false}
                        maxLength={4096}
                        aria-label="Groww daily access token"
                      />
                      <span className="form-hint">
                        Generate the token yourself on Groww. It expires daily at 06:00 IST. Do not paste your password,
                        PIN or TOTP. The token is sent once to this server and stored encrypted.
                      </span>
                    </label>
                    {growwError ? <ErrorBanner message={growwError} /> : null}
                    <div className="broker-actions">
                      <Button type="submit" variant="primary" loading={busyKey === "connect-groww"}>
                        Connect Groww
                      </Button>
                      {card.token_page_url ? (
                        <a className="btn btn-secondary btn-md" href={String(card.token_page_url)} target="_blank" rel="noreferrer noopener">
                          Official Groww token page
                        </a>
                      ) : null}
                      {card.docs_url ? (
                        <a className="btn btn-ghost btn-md" href={String(card.docs_url)} target="_blank" rel="noreferrer noopener">
                          API docs
                        </a>
                      ) : null}
                    </div>
                  </form>
                ) : null}

                {isGroww && connected ? (
                  <div className="broker-actions">
                    <Button variant="secondary" size="sm" onClick={() => void refreshBroker(card)} loading={busyKey === "refresh-" + card.key}>
                      <Icon name="refresh" size={13} /> Verify and sync
                    </Button>
                    <Button variant="secondary" size="sm" onClick={() => void fetchAccount(card)} loading={busyKey === "account-" + card.key}>
                      Fetch account (read-only)
                    </Button>
                    <Button variant="danger" size="sm" onClick={() => setConfirmDisconnect(card)}>
                      Disconnect
                    </Button>
                    {card.token_page_url ? (
                      <a className="btn btn-ghost btn-sm" href={String(card.token_page_url)} target="_blank" rel="noreferrer noopener">
                        Get new token
                      </a>
                    ) : null}
                  </div>
                ) : null}

                {!isGroww ? (
                  <div className="stack">
                    <div className="broker-actions">
                      <Button
                        variant="primary"
                        onClick={() => void connectAngel()}
                        loading={busyKey === "connect-angel"}
                        disabled={!apiAvailable}
                        title={apiAvailable ? "Open the official Angel One publisher login" : "Server is missing ANGEL_ONE_API_KEY"}
                      >
                        {connected ? "Reconnect with official Angel One login" : "Connect Angel One"}
                      </Button>
                      {connected ? (
                        <>
                          <Button variant="secondary" size="md" onClick={() => void refreshBroker(card)} loading={busyKey === "refresh-" + card.key}>
                            <Icon name="refresh" size={13} /> Verify and sync
                          </Button>
                          <Button variant="secondary" size="md" onClick={() => void fetchAccount(card)} loading={busyKey === "account-" + card.key}>
                            Fetch account (read-only)
                          </Button>
                          <Button variant="danger" size="md" onClick={() => setConfirmDisconnect(card)}>
                            Disconnect
                          </Button>
                        </>
                      ) : null}
                      {card.docs_url ? (
                        <a className="btn btn-ghost btn-md" href={String(card.docs_url)} target="_blank" rel="noreferrer noopener">
                          API docs
                        </a>
                      ) : null}
                    </div>
                    {!apiAvailable ? (
                      <Notice tone="warn">
                        Angel One is not configured on this server. Set <span className="mono">ANGEL_ONE_API_KEY</span>{" "}
                        and <span className="mono">ANGEL_ONE_REDIRECT_URI</span> in the server environment.
                      </Notice>
                    ) : (
                      <p className="small muted">
                        You will sign in on the official Angel One page. This app never sees your password, PIN or TOTP.
                        The redirect returns tokens to the server callback and stores them encrypted. Server restart keeps
                        the connection, and you can disconnect at any time.
                      </p>
                    )}
                    {connected && card.static_ip_required && !card.static_ip_registered ? (
                      <Notice tone="warn">
                        Live orders would be blocked: Angel One requires API orders from a registered static IP since
                        1 April 2026. Paper orders are unaffected. Set <span className="mono">ANGEL_ONE_STATIC_IP_REGISTERED=true</span>{" "}
                        only after you verify static IP registration in Angel One.
                      </Notice>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </Card>
          );
        })}

        {future.map((card) => (
          <Card key={card.key} title={card.name} actions={<Badge tone="neutral">Adapter slot</Badge>}>
            <EmptyState
              title="More brokers can be added"
              text="A new broker needs an official API review and an adapter that implements the same interface. No placeholder broker accepts orders."
            />
          </Card>
        ))}
      </div>

      {account ? <AccountSnapshot account={account} onClose={() => setAccount(null)} /> : null}

      <Card title="Connection safety rules" subtitle="How tokens and broker data are handled">
        <div className="split">
          <ul className="explain-list" style={{ marginTop: 0 }}>
            <li>Only official broker API endpoints are called. No screen scraping and no unofficial endpoints.</li>
            <li>You create tokens on the broker's own page. This platform never asks for passwords, PIN or TOTP.</li>
            <li>Tokens are encrypted with a server key and are never returned in API responses, logs or browser storage.</li>
            <li>Disconnect deletes the local encrypted token. Revoke the token on the broker portal if required.</li>
          </ul>
          <ul className="explain-list" style={{ marginTop: 0 }}>
            <li>Broker data is used for analysis, quotes and candle-based discovery only.</li>
            <li>Orders on this platform are paper orders filled by the local simulator, not broker fills.</li>
            <li>Live order submission stays disabled pending broker permission and compliance review.</li>
            <li>Refresh verifies credentials again. An expired or rejected token is marked clearly and cannot load data.</li>
          </ul>
        </div>
      </Card>

      <Modal
        open={confirmDisconnect !== null}
        title={"Disconnect " + (confirmDisconnect?.name || "broker") + "?"}
        onClose={() => setConfirmDisconnect(null)}
        tone="warn"
        footer={
          <>
            <Button variant="secondary" onClick={() => setConfirmDisconnect(null)} disabled={busyKey !== null}>Cancel</Button>
            <Button variant="danger" onClick={() => void disconnectBroker()} loading={busyKey === "disconnect-" + confirmDisconnect?.key}>
              Disconnect and delete local token
            </Button>
          </>
        }
      >
        <p>
          This deletes the encrypted token from this server. Active automation sessions using this broker must be
          revoked separately if any exist. The broker may keep the token valid until expiry, so revoke it in the broker
          portal if you need immediate cancellation.
        </p>
      </Modal>
    </div>
  );
}
