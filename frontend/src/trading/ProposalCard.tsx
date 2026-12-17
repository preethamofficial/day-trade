import { Badge, Button, StatusBadge } from "../components/ui";
import { inr, num, titleCase } from "../services/format";
import type { Proposal } from "../services/types";

export function ProposalCard({
  proposal,
  busy,
  onApprove,
  onReject,
}: {
  proposal: Proposal;
  busy?: boolean;
  onApprove: (id: number) => void;
  onReject: (id: number) => void;
}) {
  const p = proposal;
  const open = p.status === "proposed";
  const dismissable = p.status === "proposed" || p.status === "blocked";
  const reasons = Array.isArray(p.explanation?.reasons) ? p.explanation.reasons : [];
  const indicators = (p.explanation?.indicators || {}) as Record<string, unknown>;
  return (
    <article className={"decision-card " + (open ? "allowed" : "blocked")}>
      <div className="decision-head">
        <div className="row">
          <span className="symbol">{p.symbol}</span>
          <Badge tone={p.side === "BUY" ? "info" : "warn"}>{p.side}</Badge>
          <Badge tone="neutral">{titleCase(p.mode)}</Badge>
          <StatusBadge status={p.status} />
          {p.exit_reason ? <Badge tone="warn">{titleCase(p.exit_reason)}</Badge> : null}
        </div>
        <div className="row">
          {open ? (
            <Button variant="success" size="sm" loading={busy} onClick={() => onApprove(p.id)}>
              Approve paper order
            </Button>
          ) : null}
          {dismissable && !open ? (
            <Button variant="ghost" size="sm" loading={busy} onClick={() => onReject(p.id)}>
              Dismiss
            </Button>
          ) : null}
          {open ? (
            <Button variant="secondary" size="sm" loading={busy} onClick={() => onReject(p.id)}>
              Reject
            </Button>
          ) : null}
        </div>
      </div>
      <p className="small soft" style={{ marginTop: 6 }}>{p.reason || "No reason recorded."}</p>
      <div className="trade-metrics">
        <div className="metric"><span>Qty</span><strong>{p.qty}</strong></div>
        <div className="metric"><span>Price</span><strong>{inr(p.price)}</strong></div>
        <div className="metric"><span>Stop</span><strong>{p.stop_price ? inr(p.stop_price) : "-"}</strong></div>
        <div className="metric"><span>Target</span><strong>{p.target_price ? inr(p.target_price) : "-"}</strong></div>
        <div className="metric"><span>Est. charges</span><strong>{inr(p.estimated_charges_inr)}</strong></div>
        <div className="metric"><span>Reward / risk</span><strong>{p.risk_reward ? num(p.risk_reward) : "-"}</strong></div>
      </div>
      {reasons.length > 0 ? (
        <ul className="explain-list">
          {reasons.slice(0, 6).map((line, idx) => (
            <li key={idx}>{line}</li>
          ))}
        </ul>
      ) : null}
      {Object.keys(indicators).length > 0 ? (
        <div className="chip-row" style={{ marginTop: 8 }}>
          {Object.entries(indicators)
            .filter(([, value]) => typeof value === "number")
            .slice(0, 8)
            .map(([key, value]) => (
              <span className="chip" key={key}>
                {titleCase(key)}: {num(Number(value))}
              </span>
            ))}
        </div>
      ) : null}
      {p.status === "proposed" ? (
        <p className="small muted" style={{ marginTop: 8 }}>
          Proposed at {new Date(p.created_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", hour12: false })}.
          Approval re-runs every backend risk check before a paper fill.
        </p>
      ) : null}
      {p.decided_by ? (
        <p className="small muted" style={{ marginTop: 6 }}>Decided by {p.decided_by}</p>
      ) : null}
    </article>
  );
}
