import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorMessage } from "../services/api";
import { dateTime, inr, num, titleCase } from "../services/format";
import type { Execution, Order } from "../services/types";
import type { PageProps } from "../pages/pageTypes";
import {
  Badge, Button, Card, EmptyState, ErrorBanner, LoadingState, Notice, Stat, StatusBadge,
} from "../components/ui";
import { Icon } from "../components/Icon";

const STATUS_FILTERS = ["all", "filled", "partial", "rejected", "cancelled", "blocked"];

export function OrdersPage() {
  const [orders, setOrders] = useState<Order[]>([]);
  const [executions, setExecutions] = useState<Execution[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("all");
  const [symbolFilter, setSymbolFilter] = useState("");

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [o, e] = await Promise.all([api.trading.orders(), api.trading.executions()]);
      setOrders(o.orders);
      setExecutions(e.executions);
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
    }, 12000);
    return () => window.clearInterval(timer);
  }, [load]);

  const filtered = useMemo(() => {
    const sym = symbolFilter.trim().toUpperCase();
    return orders.filter((o) => {
      if (statusFilter !== "all" && o.status !== statusFilter) return false;
      if (sym && !o.symbol.includes(sym)) return false;
      return true;
    });
  }, [orders, statusFilter, symbolFilter]);

  const filledCount = orders.filter((o) => o.status === "filled" || o.status === "partial").length;
  const rejectedCount = orders.filter((o) => o.status === "rejected").length;
  const totalCharges = orders.reduce((sum, o) => sum + Number(o.charges_estimated_inr || 0), 0);
  const totalValue = executions.reduce((sum, e) => sum + Number(e.value_inr || 0), 0);

  if (loading && orders.length === 0 && executions.length === 0) {
    return <div className="page"><LoadingState label="Loading orders and executions..." /></div>;
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Orders and executions</h1>
          <p>
            Complete paper order history. Every order uses the paper simulator. No real broker order was sent and no
            broker order ID is expected.
          </p>
        </div>
        <Button variant="secondary" onClick={() => void load()} loading={loading}>
          <Icon name="refresh" size={14} /> Refresh
        </Button>
      </div>
      {error ? <ErrorBanner message={error} onRetry={() => void load()} /> : null}
      <Notice tone="info">
        Paper fills are simulated with adverse slippage and estimated charges. Actual broker charges are not available,
        so the actual charge field stays empty until a real broker confirmation exists (live execution is disabled).
      </Notice>

      <div className="stats-grid">
        <Stat label="Orders" value={String(orders.length)} sub={orders.length + " recorded today and earlier"} />
        <Stat label="Filled or partial" value={String(filledCount)} tone="good" />
        <Stat label="Rejected" value={String(rejectedCount)} tone={rejectedCount ? "bad" : undefined} sub="Risk or simulator rejection" />
        <Stat label="Executions" value={String(executions.length)} sub="Simulated paper fills" />
        <Stat label="Execution value" value={inr(totalValue)} sub="Total paper turnover" />
        <Stat label="Estimated charges" value={inr(totalCharges)} sub="Not broker billed" />
      </div>

      <Card
        title="Paper orders"
        subtitle={filtered.length + " of " + orders.length + " order(s)"}
        actions={
          <div className="row">
            <input
              className="input"
              style={{ width: 150 }}
              placeholder="Filter symbol"
              value={symbolFilter}
              onChange={(e) => setSymbolFilter(e.target.value)}
              aria-label="Filter orders by symbol"
            />
            <select
              className="select"
              style={{ width: 150 }}
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Filter orders by status"
            >
              {STATUS_FILTERS.map((s) => <option key={s} value={s}>{titleCase(s)}</option>)}
            </select>
          </div>
        }
      >
        {orders.length === 0 ? (
          <EmptyState title="No paper orders yet" text="Approve a proposal or run an authorized automation session to create paper orders." />
        ) : filtered.length === 0 ? (
          <EmptyState title="No orders match the filter" text="Clear the symbol or status filter to see all paper orders." />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Created</th><th>Order ref</th><th>Mode</th><th>Symbol</th><th>Side</th><th>Qty filled</th>
                  <th>Price</th><th>Avg fill</th><th>Status</th><th>Est. charges</th><th>Actual charges</th><th>Exit / error</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((o) => (
                  <tr key={o.id}>
                    <td className="nowrap">{dateTime(o.created_at)}</td>
                    <td className="mono">{o.order_ref}</td>
                    <td><Badge tone="neutral">{titleCase(o.mode)}</Badge><div className="small muted">{o.broker}</div></td>
                    <td><strong>{o.symbol}</strong></td>
                    <td><Badge tone={o.side === "BUY" ? "info" : "warn"}>{o.side}</Badge></td>
                    <td>{o.filled_qty} / {o.qty}</td>
                    <td>{o.price !== null ? num(o.price) : "-"}</td>
                    <td>{o.avg_fill_price !== null ? num(o.avg_fill_price) : "-"}</td>
                    <td><StatusBadge status={o.status} /></td>
                    <td>{inr(o.charges_estimated_inr)}</td>
                    <td>{o.charges_actual_inr !== null ? inr(o.charges_actual_inr) : <span className="muted">Not available</span>}</td>
                    <td className="small soft">
                      {o.exit_reason ? <Badge tone="warn">{titleCase(o.exit_reason)}</Badge> : null}
                      {o.error ? <div className="neg">{o.error}</div> : null}
                      {o.reason ? <div>{o.reason}</div> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Execution history" subtitle={executions.length + " paper fill(s)"}>
        {executions.length === 0 ? (
          <EmptyState title="No executions yet" />
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Executed</th><th>Execution ID</th><th>Order</th><th>Qty</th><th>Price</th><th>Value</th>
                  <th>Est. charges</th><th>Actual charges</th><th>Source</th><th>Verified</th>
                </tr>
              </thead>
              <tbody>
                {executions.map((ex) => (
                  <tr key={ex.id}>
                    <td className="nowrap">{dateTime(ex.executed_at)}</td>
                    <td className="mono">{ex.broker_trade_id || "-"}</td>
                    <td>#{ex.order_id}</td>
                    <td>{ex.qty}</td>
                    <td>{num(ex.price)}</td>
                    <td>{inr(ex.value_inr)}</td>
                    <td>{inr(ex.charges_estimated_inr)}</td>
                    <td>{ex.charges_actual_inr !== null ? inr(ex.charges_actual_inr) : <span className="muted">Not available</span>}</td>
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
