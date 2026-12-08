import React, { ReactNode, useCallback, useEffect, useState } from "react";
import { api, fmt } from "./api";

export function useLoad<T>(url: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const reload = useCallback(() => {
    if (!url) return;
    setLoading(true);
    api
      .get<T>(url)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, ...deps]);
  useEffect(reload, [reload]);
  return { data, error, loading, reload, setData };
}

const TONE: Record<string, string> = {
  high: "red", critical: "red", gap: "red", low: "gray", medium: "amber", unknown: "amber", stale: "amber",
  assumed: "amber", confirmed: "green", verified: "green", covered: "green", approved: "green", valid: "green",
  proposed: "blue", completed: "blue", rejected: "gray", restricted: "amber", hold: "red", open: "blue",
  closed: "gray", monitoring: "amber", conditional: "amber", pending: "amber", expired: "red", "no backup": "red",
  "no shortage in horizon": "green", primary: "gray", alternate: "blue", committed: "green", previewed: "amber",
  create: "green", update: "blue", unchanged: "gray", error: "red", A: "red", B: "amber", C: "gray",
};

export function Badge({ value, tone, title }: { value: ReactNode; tone?: string; title?: string }) {
  const t = tone ?? TONE[String(value)] ?? "gray";
  return (
    <span className={`badge ${t}`} title={title}>
      {value}
    </span>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="error-box">{error}</div>;
}

export function Card({ title, children, actions }: { title?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <header className="card-head">
          <h3>{title}</h3>
          <div>{actions}</div>
        </header>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return (
    <div className={`stat ${tone ?? ""}`}>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      {sub && <div className="stat-sub">{sub}</div>}
    </div>
  );
}

export function Confidence({ c }: { c: { level: string; reasons: string[] } }) {
  return (
    <div className="confidence">
      <span>Result confidence: </span>
      <Badge value={c.level} tone={c.level === "high" ? "green" : c.level === "medium" ? "amber" : "red"} />
      {c.reasons.length > 0 && (
        <ul>
          {c.reasons.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

type Series = { label: string; color: string; rows: { day: number; date: string; closing_on_hand: number; backlog: number; receipts?: number; demand?: number }[] };
export type Marker = { day: number; label: string; color?: string };

/** Net position by day (on hand above zero, backlog below). Hover for a per-day readout. */
export function ProjectionChart({ series, height = 240, markers = [] }: { series: Series[]; height?: number; markers?: Marker[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 760;
  const H = height;
  const pad = { l: 52, r: 12, t: 18, b: 28 };
  const net = (r: Series["rows"][number]) => r.closing_on_hand - r.backlog;
  const all = series.flatMap((s) => s.rows.map(net));
  const max = Math.max(10, ...all);
  const min = Math.min(0, ...all);
  const n = Math.max(1, ...series.map((s) => s.rows.length));
  const x = (d: number) => pad.l + ((W - pad.l - pad.r) * (d - 0.5)) / n;
  const y = (v: number) => pad.t + ((H - pad.t - pad.b) * (max - v)) / (max - min || 1);
  const ticks = [max, max / 2, 0, min / 2, min].filter((v, i, a) => a.indexOf(v) === i);
  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - rect.left) / rect.width) * W;
    const d = Math.round(((px - pad.l) / (W - pad.l - pad.r)) * n + 0.5);
    setHover(d >= 1 && d <= n ? d : null);
  };
  const hoverRows = hover ? series.map((s) => ({ s, r: s.rows.find((r) => r.day === hover) })) : [];
  const firstShort = series.map((s) => ({ s, r: s.rows.find((r) => r.backlog > 0) }));
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Projected net position by day" onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        <rect x={pad.l} y={y(0)} width={W - pad.l - pad.r} height={Math.max(0, y(min) - y(0))} className="neg-zone" />
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} className={t === 0 ? "axis-zero" : "grid"} />
            <text x={pad.l - 6} y={y(t) + 4} textAnchor="end" className="tick">
              {Math.round(t)}
            </text>
          </g>
        ))}
        {Array.from({ length: n }, (_, i) => i + 1)
          .filter((d) => n <= 16 || d % Math.ceil(n / 14) === 1)
          .map((d) => (
            <text key={d} x={x(d)} y={H - 8} textAnchor="middle" className="tick">
              {d}
            </text>
          ))}
        {markers.filter((m) => m.day >= 1 && m.day <= n).map((m) => (
          <g key={m.label}>
            <line x1={x(m.day) - (W - pad.l - pad.r) / n / 2} x2={x(m.day) - (W - pad.l - pad.r) / n / 2} y1={pad.t - 6} y2={H - pad.b} stroke={m.color ?? "#667085"} strokeDasharray="4 3" />
            <text x={x(m.day) - (W - pad.l - pad.r) / n / 2 + 4} y={pad.t - 6} className="marker-label" fill={m.color ?? "#667085"}>
              {m.label}
            </text>
          </g>
        ))}
        {series.map((s) => (
          <polyline key={s.label} fill="none" stroke={s.color} strokeWidth={2.5} strokeLinejoin="round" points={s.rows.map((r) => `${x(r.day)},${y(net(r))}`).join(" ")} />
        ))}
        {firstShort.map(({ s, r }) =>
          r ? <circle key={s.label} cx={x(r.day)} cy={y(net(r))} r={5} fill="var(--panel)" stroke={s.color} strokeWidth={2.5} /> : null,
        )}
        {hover && (
          <>
            <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={H - pad.b} className="crosshair" />
            {hoverRows.map(({ s, r }) => (r ? <circle key={s.label} cx={x(hover)} cy={y(net(r))} r={4} fill={s.color} /> : null))}
          </>
        )}
      </svg>
      {hover && hoverRows[0]?.r && (
        <div className="chart-tip" style={{ left: `${(x(hover) / W) * 100}%` }}>
          <strong>
            Day {hover} · {new Date(hoverRows[0].r.date + "T00:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}
          </strong>
          {hoverRows.map(({ s, r }) =>
            r ? (
              <div key={s.label}>
                <i style={{ background: s.color }} /> {s.label}:{" "}
                {r.backlog > 0 ? <b className="neg">backlog {Math.round(r.backlog)}</b> : <b>on hand {Math.round(r.closing_on_hand)}</b>}
                {r.receipts ? <span className="muted"> (+{Math.round(r.receipts)} in)</span> : null}
              </div>
            ) : null,
          )}
        </div>
      )}
      <div className="legend">
        {series.map((s) => (
          <span key={s.label}>
            <i style={{ background: s.color }} /> {s.label}
          </span>
        ))}
        <span className="muted">○ first shortage · shaded = backlog · hover for daily values</span>
      </div>
    </div>
  );
}

export function DayTable({ rows, firstShortageDay }: { rows: any[]; firstShortageDay?: number | null }) {
  return (
    <div className="table-wrap">
      <table className="dense">
        <thead>
          <tr>
            <th>Day</th>
            <th>Date</th>
            <th className="num">Opening</th>
            <th className="num">+ Receipts</th>
            <th className="num">− Demand</th>
            <th className="num">On hand</th>
            <th className="num">Backlog</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.day} className={r.backlog > 0 ? (r.day === firstShortageDay ? "row-first-short" : "row-short") : ""}>
              <td>{r.day}</td>
              <td>{fmt.date(r.date)}</td>
              <td className="num">{fmt.n(r.opening)}</td>
              <td className="num">{r.receipts ? fmt.n(r.receipts) : ""}</td>
              <td className="num">{fmt.n(r.demand)}</td>
              <td className="num">{fmt.n(r.closing_on_hand)}</td>
              <td className="num">{r.backlog ? fmt.n(r.backlog) : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Field({ label, children, hint }: { label: ReactNode; children: ReactNode; hint?: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}
