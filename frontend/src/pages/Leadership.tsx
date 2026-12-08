// Leadership dashboard (Batch 11): money at risk, the biggest risks, the trend, whether past
// decisions worked, and the monthly report as PDF or Excel. Rules in backend/app/leadership.py.
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { download, fmt } from "../api";
import { Badge, Card, ErrorBox, useLoad } from "../components";
import { Empty, Help, Skeleton, useToast } from "../ui";

type Change = { previous: number; delta: number; pct: number | null; direction: "up" | "down" | "flat"; good: boolean | null } | null;

export const money = (v: number | null | undefined) => {
  if (v === null || v === undefined) return "—";
  const a = Math.abs(v);
  const s = a >= 1e6 ? `$${(a / 1e6).toFixed(2)}M` : a >= 1e4 ? `$${(a / 1e3).toFixed(1)}k` : `$${a.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
  return (v < 0 ? "−" : "") + s;
};

const MONEY_KEYS = new Set(["revenue_at_risk", "single_source_revenue_per_day", "commodity_cost_per_day", "response_spend_30d"]);

function ChangeText({ c, k, since }: { c: Change; k: string; since: string | null }) {
  if (!c) return <span className="muted">no earlier figure</span>;
  if (c.direction === "flat") return <span className="muted">no change since {fmt.date(since)}</span>;
  const amt = MONEY_KEYS.has(k) ? money(Math.abs(c.delta)) : Math.abs(c.delta).toLocaleString();
  const cls = c.good === null ? "muted" : c.good ? "chg-good" : "chg-bad";
  return (
    <span className={cls}>
      {c.direction === "up" ? "▲" : "▼"} {amt}
      {c.pct !== null && ` (${Math.abs(c.pct).toFixed(0)}%)`} <span className="muted">since {fmt.date(since)}</span>
    </span>
  );
}

const OUTCOME: Record<string, [string, string]> = {
  worked: ["Worked", "green"],
  fell_short: ["Fell short", "red"],
  too_early: ["Too early", "blue"],
  no_data: ["No data", "gray"],
};

// ------------------------------------------------------------------ weekly trend (single series)
function TrendChart({ points }: { points: any[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const box = useRef<SVGSVGElement>(null);
  const W = 720, H = 220, L = 64, R = 16, T = 14, B = 28;
  const pts = points.filter((p) => p.revenue_at_risk !== null);
  if (pts.length < 2) return <p className="muted">The trend appears once two weeks of figures are recorded.</p>;
  const max = Math.max(...pts.map((p) => p.revenue_at_risk)) * 1.1 || 1;
  const x = (i: number) => L + (i * (W - L - R)) / (pts.length - 1);
  const y = (v: number) => T + (H - T - B) * (1 - v / max);
  const firstReal = pts.findIndex((p) => p.source !== "seed");
  const path = (from: number, to: number) =>
    pts.slice(from, to + 1).map((p, i) => `${i ? "L" : "M"}${x(from + i).toFixed(1)},${y(p.revenue_at_risk).toFixed(1)}`).join(" ");
  const area = `${path(0, pts.length - 1)} L${x(pts.length - 1)},${H - B} L${x(0)},${H - B} Z`;
  const ticks = [0, 0.5, 1].map((f) => (max / 1.1) * f);
  const onMove = (e: React.MouseEvent) => {
    const r = box.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const i = Math.round(((px - L) / (W - L - R)) * (pts.length - 1));
    setHover(Math.min(Math.max(i, 0), pts.length - 1));
  };
  const h = hover !== null ? pts[hover] : null;
  return (
    <div className="trend">
      <svg ref={box} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Revenue at risk, week by week" onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {ticks.map((v) => (
          <g key={v}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} className="grid" />
            <text x={L - 8} y={y(v) + 4} textAnchor="end" className="axis">
              {money(v)}
            </text>
          </g>
        ))}
        <path d={area} className="trend-area" />
        {firstReal > 0 && <path d={path(0, firstReal)} className="trend-line sample" />}
        <path d={path(Math.max(firstReal, 0), pts.length - 1)} className="trend-line" />
        {pts.map((p, i) =>
          i % Math.max(1, Math.ceil(pts.length / 7)) === 0 || i === pts.length - 1 ? (
            <text key={p.date} x={x(i)} y={H - 8} textAnchor="middle" className="axis">
              {new Date(p.date + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" })}
            </text>
          ) : null,
        )}
        <circle cx={x(pts.length - 1)} cy={y(pts[pts.length - 1].revenue_at_risk)} r={4.5} className="trend-dot" />
        {h && (
          <g>
            <line x1={x(hover!)} x2={x(hover!)} y1={T} y2={H - B} className="crosshair" />
            <circle cx={x(hover!)} cy={y(h.revenue_at_risk)} r={4.5} className="trend-dot" />
          </g>
        )}
      </svg>
      {h && (
        <div className="trend-tip" style={{ left: `${(x(hover!) / W) * 100}%` }}>
          <strong>Week to {fmt.date(h.date)}</strong>
          <div>{money(h.revenue_at_risk)} at risk</div>
          <div className="muted">
            {h.parts_short} part{h.parts_short === 1 ? "" : "s"} short · {h.suppliers_high_risk} high-risk supplier{h.suppliers_high_risk === 1 ? "" : "s"}
          </div>
          {h.source === "seed" && <div className="muted">sample history</div>}
        </div>
      )}
      {firstReal > 0 && <p className="muted small">Dashed: sample history from before the app was in use.</p>}
    </div>
  );
}

// ------------------------------------------------------------------ share bars (one hue: magnitude)
function ShareBars({ rows, label, total }: { rows: { name: string; value: number; sub?: string }[]; label: string; total: number }) {
  if (!rows.length) return <p className="muted">Nothing at risk.</p>;
  const top = Math.max(...rows.map((r) => r.value)) || 1;
  return (
    <table className="share-table">
      <thead>
        <tr>
          <th>{label}</th>
          <th className="num">Revenue at risk</th>
          <th className="num">Share</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.name}>
            <td>
              {r.name}
              {r.sub && <div className="muted small">{r.sub}</div>}
              <div className="share-bar" aria-hidden="true">
                <span style={{ width: `${(r.value / top) * 100}%` }} />
              </div>
            </td>
            <td className="num" data-value={r.value}>{money(r.value)}</td>
            <td className="num">{total ? `${((r.value / total) * 100).toFixed(0)}%` : "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// ------------------------------------------------------------------ monthly report
function ReportCard() {
  const [month, setMonth] = useState<string>("");
  const { data, error, loading } = useLoad<any>(`/api/leadership/report${month ? `?month=${month}` : ""}`, [month]);
  const [busy, setBusy] = useState<string | null>(null);
  const toast = useToast();
  const get = async (ext: "pdf" | "xlsx") => {
    setBusy(ext);
    try {
      const name = await download(`/api/leadership/report.${ext}?month=${data.month}`, `report.${ext}`);
      toast("ok", `Saved ${name}`);
    } catch (e: any) {
      toast("error", `Download failed: ${e.message}`);
    } finally {
      setBusy(null);
    }
  };
  return (
    <Card title="Monthly report">
      <ErrorBox error={error} />
      {!data ? (
        <Skeleton rows={3} />
      ) : (
        <>
          <div className="report-controls">
          <div className="row-actions">
            <select aria-label="Report month" value={data.month} onChange={(e) => setMonth(e.target.value)}>
              {data.months.map((m: string) => (
                <option key={m} value={m}>
                  {new Date(m + "-01T00:00:00").toLocaleDateString(undefined, { month: "long", year: "numeric" })}
                </option>
              ))}
            </select>
            <button className="primary" disabled={!!busy || loading} onClick={() => get("pdf")}>
              {busy === "pdf" ? "Preparing…" : "Download PDF"}
            </button>
            <button disabled={!!busy || loading} onClick={() => get("xlsx")}>
              {busy === "xlsx" ? "Preparing…" : "Download Excel"}
            </button>
          </div>
          </div>
          <p className="muted small">
            {data.live ? `This month so far, figures as of ${fmt.date(data.as_of)}` : `Figures as recorded on ${fmt.date(data.as_of)}`}
            {data.compared_with ? `, compared with ${fmt.date(data.compared_with)}` : ""}. Two pages: headline figures, summary and
            trend, then the top risks, decision outcomes and incidents. The Excel version has the same content as sheets.
          </p>
          <ul className="report-summary">
            {data.summary.map((s: string) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ page
export default function LeadershipPage() {
  const { data: d, error } = useLoad<any>("/api/leadership/dashboard");
  const byCustomer = useMemo(
    () => (d ? d.by_customer.filter((c: any) => c.revenue_at_risk > 0).map((c: any) => ({ name: c.customer, value: c.revenue_at_risk, sub: c.products.join(", ") })) : []),
    [d],
  );
  const bySupplier = useMemo(
    () => (d ? d.by_supplier.map((s: any) => ({ name: s.supplier, value: s.revenue_at_risk, sub: `${s.parts} part${s.parts === 1 ? "" : "s"} short` })) : []),
    [d],
  );
  if (error) return <ErrorBox error={error} />;
  if (!d) return <Skeleton rows={8} />;
  const f = d.figures;
  const tile = (k: string, value: string, extra?: React.ReactNode) => (
    <div className="kpi" key={k}>
      <div className="kpi-label">{d.labels[k]}</div>
      <div className="kpi-value">{value}</div>
      <div className="kpi-sub">
        <ChangeText c={d.changes[k]} k={k} since={d.compared_with} />
      </div>
      {extra}
    </div>
  );
  const o = d.outcomes.summary;
  return (
    <div>
      <div className="page-head">
        <h1>Leadership</h1>
        <p>
          What supply risk is costing us, where it comes from, and whether our responses work. Figures as of {fmt.date(d.as_of)}.
          <Help text={d.basis} />
        </p>
      </div>

      <div className="kpi-row">
        {tile(
          "revenue_at_risk",
          money(f.revenue_at_risk),
          <div className="muted small">
            Margin at risk <strong>{money(f.margin_at_risk)}</strong>
            {f.margin_unknown && " (lower bound: some products have no margin)"}
            {f.revenue_unknown && <div>some products have no price: a lower bound</div>}
          </div>,
        )}
        {tile(
          "parts_short",
          String(f.parts_short),
          <div className="muted small">
            {f.parts_short_critical} critical (A)
            {f.parts_short_forecast_only > 0 && ` · ${f.parts_short_forecast_only} only against forecast`}
            {f.data_gaps > 0 && (
              <div>
                <a href="#data-gaps">+{f.data_gaps} resting on missing data</a>
              </div>
            )}
          </div>,
        )}
        {tile(
          "single_source_revenue_per_day",
          money(f.single_source_revenue_per_day),
          <div className="muted small">
            {f.single_points} single point{f.single_points === 1 ? "" : "s"} of failure
          </div>,
        )}
        {tile("suppliers_high_risk", String(f.suppliers_high_risk))}
      </div>
      <div className="kpi-mini">
        {["commodity_cost_per_day", "incidents_open", "actions_overdue", "exceptions_high", "decisions_awaiting", "response_spend_30d"].map((k) => (
          <div key={k}>
            <span className="muted">{d.labels[k]}</span>
            <strong>{MONEY_KEYS.has(k) ? money(f[k]) : f[k]}</strong>
          </div>
        ))}
      </div>

      <div className="grid2">
        <Card title="Revenue at risk, week by week">
          <TrendChart points={d.trend} />
        </Card>
        <ReportCard />
      </div>

      <Card title={`Top risks by revenue (${d.top_risks.length} of ${d.risks_total})`}>
        {d.top_risks.length === 0 ? (
          <Empty icon="✓" title="No parts are projected to run short in the next 28 days." />
        ) : (
          <table>
            <thead>
              <tr>
                <th>Part</th>
                <th>Plant</th>
                <th>Short from</th>
                <th className="num">Units short</th>
                <th className="num">Revenue at risk</th>
                <th className="num">Margin at risk</th>
                <th>Customers</th>
                <th>Supplier</th>
                <th>Owner</th>
                <th>Plan</th>
              </tr>
            </thead>
            <tbody>
              {d.top_risks.map((r: any) => (
                <tr key={r.key}>
                  <td>
                    <Link to={r.link}>{r.part_number}</Link> <Badge value={r.criticality} />
                    <div className="muted small">{r.description}</div>
                  </td>
                  <td className="nowrap">{r.plant_code}</td>
                  <td className="nowrap">
                    {fmt.date(r.shortage_date)}
                    <div className="muted small">{r.days_away <= 0 ? "now" : `in ${r.days_away} day${r.days_away === 1 ? "" : "s"}`}</div>
                    {r.forecast_only && <Badge value="forecast only" tone="gray" />}
                  </td>
                  <td className="num">
                    {r.units_short ? `${r.units_short.toLocaleString()} ${r.uom}` : <span className="muted" title="Short for a while, but caught up within 28 days">recovers</span>}
                  </td>
                  <td className="num" data-value={r.revenue_at_risk ?? ""}>
                    <strong>{money(r.revenue_at_risk)}</strong>
                  </td>
                  <td className="num" data-value={r.margin_at_risk ?? ""}>
                    {money(r.margin_at_risk)}
                  </td>
                  <td>{r.customers.join(", ") || "—"}</td>
                  <td>{r.suppliers.join(", ") || <Badge value="no approved source" tone="red" />}</td>
                  <td>{r.owner}</td>
                  <td>{r.plan ? <Link to="/decisions">{r.plan.label} <Badge value={r.plan.status} /></Link> : <Badge value="no plan" tone="amber" />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {d.flags.length > 0 && (
          <ul className="muted small">
            {d.flags.map((x: string) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        )}
      </Card>

      {d.data_gaps.length > 0 && (
        <Card title={`Data gaps to fix (${d.data_gaps.length})`}>
          <div id="data-gaps" />
          <p className="muted small">
            These shortages may not be real: the records they rest on are missing. They are left out of the figures above until the data is
            fixed.
          </p>
          <table>
            <thead>
              <tr>
                <th>Part</th>
                <th>Plant</th>
                <th>What is missing</th>
                <th>Would be short from</th>
                <th className="num">Revenue at risk if real</th>
                <th>Owner</th>
              </tr>
            </thead>
            <tbody>
              {d.data_gaps.map((r: any) => (
                <tr key={r.key}>
                  <td>
                    <Link to={r.link}>{r.part_number}</Link> <Badge value={r.criticality} />
                    <div className="muted small">{r.description}</div>
                  </td>
                  <td className="nowrap">{r.plant_code}</td>
                  <td>
                    <Badge value={r.data_gap} tone="amber" />
                    <div className="muted small">Count the stock or load an inventory snapshot.</div>
                  </td>
                  <td className="nowrap">{fmt.date(r.shortage_date)}</td>
                  <td className="num">{money(r.revenue_at_risk)}</td>
                  <td>{r.owner}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}

      <div className="grid2">
        <Card title="Where the money at risk sits: customers">
          <ShareBars rows={byCustomer} label="Customer" total={f.revenue_at_risk} />
          <p className="muted small">A product short of two parts is counted once, so customers add up to the total.</p>
        </Card>
        <Card title="Where the money at risk sits: suppliers">
          <ShareBars rows={bySupplier} label="Primary supplier" total={bySupplier.reduce((a: number, r: any) => a + r.value, 0)} />
          <p className="muted small">Each shortage counted in full against its supplier, so this can add up to more than the total.</p>
        </Card>
      </div>

      <Card title="Did our decisions work?">
        <div className="outcome-row">
          <div>
            <strong className="big">{o.success_rate_pct === null ? "—" : `${o.success_rate_pct}%`}</strong>
            <span className="muted"> of judged decisions worked</span>
          </div>
          <span>
            <Badge value={`${o.worked} worked`} tone="green" /> <Badge value={`${o.fell_short} fell short`} tone="red" />{" "}
            <Badge value={`${o.too_early} too early`} tone="blue" /> {o.no_data > 0 && <Badge value={`${o.no_data} no data`} tone="gray" />}
          </span>
          <span className="muted">
            {money(o.revenue_protected)} of revenue protected for {money(o.cost)} spent on judged decisions
          </span>
        </div>
        {d.outcomes.decisions.length === 0 ? (
          <Empty title="No approved decisions yet." />
        ) : (
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Part</th>
                <th>Plan</th>
                <th>Approved</th>
                <th className="num">Cost</th>
                <th className="num">
                  Covers <Help text="Revenue the plan's units are worth: the units it brought in (or, for an incident, the units the replay says it saved) × product price." />
                </th>
                <th>Outcome</th>
                <th>Why</th>
              </tr>
            </thead>
            <tbody>
              {d.outcomes.decisions.map((r: any) => (
                <tr key={r.decision_id}>
                  <td>{r.decision_id}</td>
                  <td>
                    <Link to={`/parts/${r.part_id}`}>{r.part_number}</Link> @ {r.plant_code}
                  </td>
                  <td>
                    {r.label}
                    <div className="muted small">
                      owner {r.owner}
                      {r.incident_id && (
                        <>
                          {" · "}
                          <Link to={`/incidents/${r.incident_id}/replay`}>replay</Link>
                        </>
                      )}
                    </div>
                  </td>
                  <td className="nowrap">{fmt.date(r.approved_on)}</td>
                  <td className="num" data-value={r.cost ?? ""}>{money(r.cost)}</td>
                  <td className="num" data-value={r.revenue_protected ?? ""}>{money(r.revenue_protected)}</td>
                  <td>
                    <Badge value={OUTCOME[r.outcome][0]} tone={OUTCOME[r.outcome][1]} />
                  </td>
                  <td className="small">
                    {r.evidence.join(" ")}
                    {r.verification_note && <div className="muted">Verified: {r.verification_note}</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {d.incidents.length > 0 && (
        <Card title="Open incidents">
          <ul>
            {d.incidents.map((i: any) => (
              <li key={i.id}>
                <Link to={`/incidents/${i.id}`}>{i.title}</Link> <span className="muted">since {fmt.date(i.start_date)}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <p className="muted small">Tip: hover over any table in the app and use “⤓ Excel” to download it.</p>
    </div>
  );
}
