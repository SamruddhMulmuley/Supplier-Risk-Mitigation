import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, Field, Stat, useLoad } from "../components";
import { can, useUser } from "../ctx";
import type { Downstream } from "../types";
import { Chips, Drawer, Empty, Help, Skeleton, useToast } from "../ui";
import { CustomersCard } from "./Chain";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

const money = (v: number | null | undefined) => (v === null || v === undefined ? "—" : "$" + Math.round(v).toLocaleString());
const LEVEL_TONE: Record<string, string> = { high: "red", medium: "amber", low: "green", none: "green", unknown: "gray" };
const REL: Record<string, [string, string]> = {
  direct: ["supplier site inside", "red"],
  tier2: ["hits through tier 2", "amber"],
  none: ["no exposure", "gray"],
};
const KIND_ICON: Record<string, string> = { weather: "🌀", flood: "🌊", fire: "🔥", quake: "〰", strike: "✊", port: "⚓", unrest: "⚠", other: "•" };
const signed = (v: number, digits: number) => (v < 0 ? "−$" : "$") + Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(1)}%`);

export function Level({ l }: { l: string }) {
  return <Badge value={l === "none" ? "no flags" : l} tone={LEVEL_TONE[l] ?? "gray"} />;
}

export default function SignalsPage() {
  const [tab, setTab] = useState("alerts");
  const { data, error, reload } = useLoad<Any>("/api/signals", []);
  const c = data?.counts;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Outside signals</h1>
          <p>
            What is happening outside the company that could hit supply: news and weather alerts near your suppliers, their financial health,
            country risk and raw-material prices. Readings come in through <Link to="/imports">Imports</Link> from outside feeds.
          </p>
        </div>
      </div>
      <ErrorBox error={error} />
      {!data ? (
        <Skeleton rows={8} />
      ) : (
        <>
          <div className="stats">
            <Stat label="New alerts" value={c.alerts_new} sub={`${c.alerts_exposed} touch your supply chain`} tone={c.alerts_exposed ? "red" : ""} />
            <Stat label="Suppliers in poor financial health" value={c.financial_high} sub={`${c.financial_medium} on watch`} tone={c.financial_high ? "red" : ""} />
            <Stat label="High-risk countries" value={c.countries_high} sub="sanctions or risk 4–5" tone={c.countries_high ? "red" : ""} />
            <Stat label="Commodities up 8%+ in 90 days" value={c.commodities_up} sub={`${money(data.commodity_cost_per_day)} a day on your parts`} tone={c.commodities_up ? "amber" : ""} />
          </div>
          <div className="filters">
            <Chips
              value={tab}
              onChange={(v) => setTab(v || "alerts")}
              options={[
                { value: "alerts", label: "Alerts", count: c.alerts_new, tone: c.alerts_exposed ? "red" : undefined },
                { value: "financial", label: "Financial health", count: c.financial_high + c.financial_medium },
                { value: "countries", label: "Country risk", count: c.countries_high },
                { value: "commodities", label: "Commodities", count: c.commodities_up },
              ]}
            />
            <span className="muted small">
              Last feeds: alerts {fmt.dt(data.freshness.alerts)} · credit {fmt.dt(data.freshness.financials)}
            </span>
          </div>
          {tab === "alerts" && <AlertsTab rows={data.alerts} onChanged={reload} />}
          {tab === "financial" && <FinancialTab rows={data.financial} />}
          {tab === "countries" && <CountriesTab rows={data.countries} />}
          {tab === "commodities" && <CommoditiesTab rows={data.commodities} parts={data.part_commodities} total={data.commodity_cost_per_day} />}
        </>
      )}
    </>
  );
}

// ============================================================================ alerts

function AlertsTab({ rows, onChanged }: { rows: Any[]; onChanged: () => void }) {
  const [open, setOpen] = useState<number | null>(null);
  const [view, setView] = useState("active");
  const { data: other } = useLoad<Any[]>(view === "active" ? null : `/api/signals/alerts?status=${view}`, [view]);
  const list = view === "active" ? rows : other;
  return (
    <Card
      title="Alerts near your supply chain"
      actions={
        <Chips
          value={view}
          onChange={(v) => setView(v || "active")}
          options={[
            { value: "active", label: "Active" },
            { value: "incident", label: "Became incidents" },
            { value: "dismissed", label: "Dismissed" },
          ]}
        />
      }
    >
      {!list ? (
        <Skeleton />
      ) : list.length === 0 ? (
        <Empty icon="✓" title="No alerts here" />
      ) : (
        <div className="alert-list">
          {list.map((a) => {
            const e = a.exposure;
            const [label, tone] = REL[e.relevance];
            return (
              <button key={a.id} className={`alert-row rel-${e.relevance}`} onClick={() => setOpen(a.id)}>
                <span className="alert-icon">{KIND_ICON[a.kind] ?? "•"}</span>
                <span className="alert-main">
                  <strong>{a.title}</strong>
                  <span className="muted small">
                    {a.source} · {fmt.date(a.starts_on)} for {a.expected_days} d · {e.where}
                    {e.nearest_site && e.relevance === "none" && <> · nearest site {e.nearest_site.code} at {fmt.n(e.nearest_site.km)} km</>}
                  </span>
                  {e.relevance !== "none" && (
                    <span className="small">
                      {e.sites.length > 0 && <>Inside: {e.sites.join(", ")}. </>}
                      {e.indirect_sites.length > 0 && (
                        <>
                          Through {e.tier2.join(", ")}: {e.indirect_sites.join(", ")}.{" "}
                        </>
                      )}
                      {e.parts_short > 0 ? (
                        <strong className="text-red">
                          {fmt.plural(e.parts_short, "part")} run short · {fmt.n(e.finished_units_short)} units · {money(e.revenue_at_risk)}
                        </strong>
                      ) : (
                        <span className="muted">{fmt.plural(e.parts_touched, "part")} touched, covered by stock or other sources</span>
                      )}
                    </span>
                  )}
                </span>
                <span className="alert-tags">
                  <Badge value={a.severity} />
                  <Badge value={label} tone={tone} />
                  <Badge value={a.status} tone={a.status === "new" ? "blue" : "gray"} />
                </span>
              </button>
            );
          })}
        </div>
      )}
      {open !== null && (
        <AlertDrawer
          id={open}
          onClose={() => setOpen(null)}
          onChanged={() => {
            onChanged();
          }}
        />
      )}
    </Card>
  );
}

function AlertDrawer({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const { user, refresh } = useUser();
  const toast = useToast();
  const nav = useNavigate();
  const { data: a, error, setData } = useLoad<Any>(`/api/signals/alerts/${id}`, [id]);
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const act = (verb: string, msg: string) =>
    api
      .post<Any>(`/api/signals/alerts/${id}/${verb}`, verb === "incident" ? {} : { note })
      .then((r) => {
        refresh();
        onChanged();
        toast("ok", msg);
        if (verb === "incident") nav(`/incidents/${r.incident_id}`);
        else setData({ ...a, ...r });
      })
      .catch((e) => setErr(e.message));
  return (
    <Drawer title={a ? `${KIND_ICON[a.kind] ?? ""} ${a.title}` : "Alert"} onClose={onClose}>
      <ErrorBox error={error} />
      {!a ? (
        <Skeleton />
      ) : (
        <>
          <p className="small">
            <Badge value={a.severity} /> <Badge value={REL[a.exposure.relevance][0]} tone={REL[a.exposure.relevance][1]} /> {a.source} · ref {a.ref} ·
            from {fmt.date(a.starts_on)} to {fmt.date(a.ends_on)} · {a.exposure.where}
            {a.url && (
              <>
                {" "}
                · <a href={a.url} target="_blank" rel="noreferrer">source</a>
              </>
            )}
          </p>
          {a.status !== "new" && (
            <p className="small muted">
              {a.status} by {a.reviewed_by} {fmt.dt(a.reviewed_at)} {a.note && <>— {a.note}</>}
              {a.incident_id && (
                <>
                  {" "}
                  → <Link to={`/incidents/${a.incident_id}`}>incident #{a.incident_id}</Link>
                </>
              )}
            </p>
          )}
          {a.detail.tier2.length > 0 && (
            <p className="small">
              Tier-2 companies inside: <strong>{a.detail.tier2.map((x: Any) => `${x.name} (${x.city})`).join(", ")}</strong>, which supply{" "}
              {a.detail.indirect_sites.join(", ")}.
            </p>
          )}
          {a.detail.affected.length > 0 ? (
            <table className="dense">
              <thead>
                <tr>
                  <th>Part @ plant</th>
                  <th>Cover</th>
                  <th>Outcome</th>
                </tr>
              </thead>
              <tbody>
                {a.detail.affected.map((x: Any) => (
                  <tr key={`${x.part_id}-${x.plant_id}`}>
                    <td>
                      <Link to={`/parts/${x.part_id}?plant_id=${x.plant_id}`}>{x.part_number}</Link> @ {x.plant_code} <Badge value={x.criticality} />
                      <div className="muted small">{x.hit_sources.map((h: Any) => h.why).join("; ")}</div>
                    </td>
                    <td>{x.days_of_cover ?? "—"} d</td>
                    <td className="small">
                      {x.covered ? (
                        <>covered by {x.covered_by.join(", ")}</>
                      ) : x.part_units_short > 0 ? (
                        <strong className="text-red">{fmt.n(x.part_units_short)} short</strong>
                      ) : (
                        "stock lasts"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="muted small">Nothing you buy comes from inside this area.</p>
          )}
          <CustomersCard d={a.detail.impact as Downstream} title="Customers short if it lasts as expected" />
          <p className="muted small">{a.detail.basis}</p>
          {can(user, "analyst") && a.status !== "incident" && (
            <>
              <Field label="Note">
                <input value={note} onChange={(e) => setNote(e.target.value)} aria-label="Alert note" placeholder="e.g. Supplier confirms no impact" />
              </Field>
              <div className="btn-row">
                {a.exposure.sites.length + a.exposure.indirect_sites.length > 0 && (
                  <button className="primary" onClick={() => act("incident", "Incident opened.")}>
                    Open incident for {fmt.plural(a.exposure.sites.length + a.exposure.indirect_sites.length, "site")}
                  </button>
                )}
                {a.status === "new" && <button onClick={() => act("review", "Marked reviewed.")}>Mark reviewed</button>}
                {a.status !== "dismissed" ? (
                  <button disabled={note.trim().length < 5} onClick={() => act("dismiss", "Alert dismissed.")}>
                    Dismiss
                  </button>
                ) : (
                  <button onClick={() => act("reopen", "Alert reopened.")}>Reopen</button>
                )}
              </div>
            </>
          )}
          <ErrorBox error={err} />
        </>
      )}
    </Drawer>
  );
}

// ============================================================================ financial

function FinancialTab({ rows }: { rows: Any[] }) {
  return (
    <Card
      title={
        <>
          Supplier financial health{" "}
          <Help text="High: bankruptcy filing, going-concern warning, default probability 5%+ or rating CCC+ or worse. Medium: default probability 2%+, rating B- or worse, or down 2+ notches since the last reading. A high reading opens a Supplier Action for the supplier's owner." />
        </>
      }
    >
      <div className="table-wrap">
        <table className="dense">
          <thead>
            <tr>
              <th>Supplier</th>
              <th>Level</th>
              <th>Rating</th>
              <th className="num">Default prob.</th>
              <th>Why</th>
              <th>Only source for</th>
              <th className="num">Revenue/day on those</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.supplier_id}>
                <td>
                  <Link to={`/suppliers/${r.supplier_id}`}>{r.supplier}</Link> <span className="muted small">{r.country}</span>
                  {r.latest && <div className="muted small">as of {fmt.date(r.latest.as_of)}</div>}
                </td>
                <td>
                  <Level l={r.level} />
                </td>
                <td>
                  {r.latest?.rating ?? "—"}
                  {r.previous?.rating && r.previous.rating !== r.latest?.rating && <span className="muted small"> was {r.previous.rating}</span>}
                </td>
                <td className="num">
                  {r.latest?.default_prob_pct != null ? `${r.latest.default_prob_pct}%` : "—"}
                  {r.previous?.default_prob_pct != null && <div className="muted small">was {r.previous.default_prob_pct}%</div>}
                </td>
                <td className="small">{r.flags.map((f: Any) => f.label).join(" · ") || (r.latest ? "" : <span className="muted">no reading</span>)}</td>
                <td className="small">{r.sole_source.join(", ") || "—"}</td>
                <td className="num">{r.sole_source.length ? money(r.sole_revenue_per_day) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

export function FinancialCard({ f }: { f: Any }) {
  if (!f) return null;
  return (
    <Card title={<>Financial health <Level l={f.level} /></>}>
      {!f.latest ? (
        <p className="muted small">No credit reading on file. Import one with the financials template.</p>
      ) : (
        <>
          {f.flags.length > 0 && <p className="small">{f.flags.map((x: Any) => x.label).join(" · ")}</p>}
          <table className="dense">
            <thead>
              <tr>
                <th>As of</th>
                <th>Source</th>
                <th>Rating</th>
                <th className="num">Default prob.</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {f.history.map((h: Any, i: number) => (
                <tr key={i}>
                  <td>{fmt.date(h.as_of)}</td>
                  <td className="small">{h.source}</td>
                  <td>{h.rating ?? "—"}</td>
                  <td className="num">{h.default_prob_pct != null ? `${h.default_prob_pct}%` : "—"}</td>
                  <td className="small">
                    {h.bankruptcy_filing && <Badge value="bankruptcy filing" tone="red" />} {h.going_concern && <Badge value="going concern" tone="red" />} {h.notes}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Card>
  );
}

// ============================================================================ countries

function CountriesTab({ rows }: { rows: Any[] }) {
  return (
    <Card
      title={
        <>
          Country risk and what you source there{" "}
          <Help text="Overall risk 1 (low) to 5 (severe). Spend is estimated from the last 90 days of receipts at the approved unit price, times 365/90. Tariff cost = that spend × the tariff. A sanction opens a Supplier Action for each supplier with a site there." />
        </>
      }
    >
      <div className="table-wrap">
        <table className="dense">
          <thead>
            <tr>
              <th>Country</th>
              <th>Level</th>
              <th>Risk</th>
              <th className="num">Tariff</th>
              <th>Supplier sites</th>
              <th>No source elsewhere</th>
              <th className="num">Spend / year</th>
              <th className="num">Tariff cost / year</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.country}>
                <td>
                  <strong>{r.country}</strong>
                  {r.reading?.notes && <div className="muted small">{r.reading.notes}</div>}
                </td>
                <td>
                  <Level l={r.level} />
                  {r.reading?.sanctions && <Badge value="sanctions" tone="red" />}
                </td>
                <td className="small">
                  {r.reading ? (
                    <>
                      overall {r.reading.overall}/5{r.reading.political && <>, political {r.reading.political}/5</>}
                      {r.change?.overall ? <span className="text-red"> ({r.change.overall > 0 ? "+" : ""}{r.change.overall})</span> : null}
                    </>
                  ) : (
                    <span className="muted">no reading</span>
                  )}
                </td>
                <td className="num">
                  {r.reading?.tariff_pct != null ? `${r.reading.tariff_pct}%` : "—"}
                  {r.change?.tariff_pct ? <div className="text-red small">+{r.change.tariff_pct} pts since {fmt.date(r.change.since)}</div> : null}
                </td>
                <td className="small">
                  {r.sites.join(", ") || "—"}
                  {r.tier2.length > 0 && <div className="muted">tier 2: {r.tier2.join(", ")}</div>}
                </td>
                <td className="small">{r.only_from_here.length ? <strong>{r.only_from_here.join(", ")}</strong> : "—"}</td>
                <td className="num">{money(r.spend_per_year)}</td>
                <td className="num">{r.tariff_cost_per_year ? <strong>{money(r.tariff_cost_per_year)}</strong> : money(r.tariff_cost_per_year)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

// ============================================================================ commodities

function Spark({ series }: { series: Any[] }) {
  if (series.length < 2) return null;
  const ys = series.map((s) => s.price);
  const lo = Math.min(...ys);
  const hi = Math.max(...ys);
  const w = 120;
  const h = 28;
  const pts = ys.map((y, i) => `${(i / (ys.length - 1)) * w},${hi === lo ? h / 2 : h - ((y - lo) / (hi - lo)) * h}`).join(" ");
  const up = ys[ys.length - 1] >= ys[0];
  return (
    <svg width={w} height={h} className="spark" role="img" aria-label="price trend">
      <polyline points={pts} fill="none" stroke={up ? "var(--red)" : "var(--green)"} strokeWidth="1.5" />
    </svg>
  );
}

function CommoditiesTab({ rows, parts, total }: { rows: Any[]; parts: Any[]; total: number }) {
  return (
    <>
      <Card title="Raw-material prices">
        <div className="table-wrap">
          <table className="dense">
            <thead>
              <tr>
                <th>Commodity</th>
                <th className="num">Latest</th>
                <th className="num">30 days</th>
                <th className="num">90 days</th>
                <th>6 months</th>
                <th>Level</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.commodity}>
                  <td>
                    <strong>{c.commodity}</strong> <span className="muted small">{fmt.date(c.as_of)}</span>
                  </td>
                  <td className="num">
                    {fmt.n(c.latest, 2)} <span className="muted small">{c.unit}</span>
                  </td>
                  <td className="num">{pct(c.change_30d_pct)}</td>
                  <td className="num">
                    <strong className={c.change_90d_pct >= 8 ? "text-red" : ""}>{pct(c.change_90d_pct)}</strong>
                  </td>
                  <td>
                    <Spark series={c.series} />
                  </td>
                  <td>
                    <Level l={c.level} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <PartCommodityTable
        rows={parts}
        title={
          <>
            What it does to your parts: {money(total)} a day{" "}
            <Help text="Cost change per unit = commodity per unit × price change over 90 days × the share the supplier passes on. Per day = per unit × average daily demand over the next 28 days (all plants)." />
          </>
        }
      />
    </>
  );
}

export function PartCommodityTable({ rows, title }: { rows: Any[]; title: React.ReactNode }) {
  return (
    <Card title={title}>
      {rows.length === 0 ? (
        <p className="muted small">No commodity content recorded. Import it with the part_commodities template.</p>
      ) : (
        <div className="table-wrap">
          <table className="dense">
            <thead>
              <tr>
                <th>Part</th>
                <th>Commodity</th>
                <th className="num">Per unit</th>
                <th className="num">90-day move</th>
                <th className="num">Cost change / unit</th>
                <th className="num">Of unit cost</th>
                <th className="num">Per day</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p, i) => (
                <tr key={i}>
                  <td>
                    <Link to={`/parts/${p.part_id}`}>{p.part_number}</Link> <span className="muted small">{p.description}</span>
                  </td>
                  <td>
                    {p.commodity}
                    {p.passthrough_pct < 100 && <div className="muted small">{p.passthrough_pct}% passed on</div>}
                  </td>
                  <td className="num small">
                    {p.qty_per_unit} {p.unit.split("/")[1] ?? ""}
                  </td>
                  <td className="num">{pct(p.change_90d_pct)}</td>
                  <td className="num">{p.cost_change_per_unit != null ? signed(p.cost_change_per_unit, 3) : "—"}</td>
                  <td className="num">{p.pct_of_unit_cost != null ? `${p.pct_of_unit_cost}%` : "—"}</td>
                  <td className="num">{p.cost_change_per_day != null ? <strong>{signed(p.cost_change_per_day, 2)}</strong> : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
