import { useId } from "react";
import { inr, timeOnly } from "../services/format";

interface Point {
  time: string;
  equity_inr: number;
  net_pnl_inr: number;
}

export function EquityChart({ points, height = 220 }: { points: Point[]; height?: number }) {
  const gradientId = useId().replace(/:/g, "");
  if (!points || points.length === 0) {
    return (
      <div className="chart-empty" role="img" aria-label="No equity snapshots yet">
        No equity snapshots yet. Run a scan or monitor positions to record one.
      </div>
    );
  }
  const width = 660;
  const padL = 64;
  const padR = 16;
  const padT = 16;
  const padB = 30;
  const values = points.map((p) => Number(p.equity_inr));
  const minVal = Math.min(...values);
  const maxVal = Math.max(...values);
  const span = maxVal - minVal || Math.max(1, maxVal * 0.01);
  const yMin = minVal - span * 0.15;
  const yMax = maxVal + span * 0.15;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;
  const x = (i: number) =>
    padL + (points.length === 1 ? innerW / 2 : (i / (points.length - 1)) * innerW);
  const y = (v: number) => padT + ((yMax - v) / (yMax - yMin || 1)) * innerH;
  const coords = points.map((p, i) => [x(i), y(Number(p.equity_inr))] as const);
  const line = coords.map(([cx, cy], i) => (i === 0 ? "M" : "L") + cx.toFixed(1) + " " + cy.toFixed(1)).join(" ");
  const area = line + " L" + x(points.length - 1).toFixed(1) + " " + (height - padB) + " L" + padL + " " + (height - padB) + " Z";
  const gridLines = [0, 0.25, 0.5, 0.75, 1];
  const labelEvery = Math.max(1, Math.ceil(points.length / 5));
  return (
    <svg
      className="equity-chart"
      viewBox={"0 0 " + width + " " + height}
      role="img"
      aria-label="Paper equity curve"
      preserveAspectRatio="xMidYMid meet"
    >
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.35" />
          <stop offset="100%" stopColor="var(--accent)" stopOpacity="0.02" />
        </linearGradient>
      </defs>
      {gridLines.map((f) => {
        const gy = padT + f * innerH;
        const value = yMax - f * (yMax - yMin);
        return (
          <g key={f}>
            <line x1={padL} x2={width - padR} y1={gy} y2={gy} className="chart-grid" />
            <text x={padL - 8} y={gy + 4} textAnchor="end" className="chart-axis">
              {inr(value, 0)}
            </text>
          </g>
        );
      })}
      <path d={area} fill={"url(#" + gradientId + ")"} />
      <path d={line} className="chart-line" />
      {coords.map(([cx, cy], i) => (
        <circle key={i} cx={cx} cy={cy} r={points.length > 40 ? 1.6 : 2.6} className="chart-dot">
          <title>{timeOnly(points[i].time) + " " + inr(points[i].equity_inr)}</title>
        </circle>
      ))}
      {points.map((p, i) =>
        i % labelEvery === 0 || i === points.length - 1 ? (
          <text key={i} x={x(i)} y={height - 8} textAnchor="middle" className="chart-axis">
            {timeOnly(p.time)}
          </text>
        ) : null,
      )}
    </svg>
  );
}
