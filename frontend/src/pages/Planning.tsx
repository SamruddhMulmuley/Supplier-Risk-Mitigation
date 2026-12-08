import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, Field, Stat, useLoad } from "../components";
import { can, useUser } from "../ctx";
import { Chips, Empty, Help, Skeleton, useToast } from "../ui";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

const money = (v: number | null | undefined) => (v === null || v === undefined ? "—" : "$" + Math.round(v).toLocaleString());
const n0 = (v: number | null | undefined) => (v === null || v === undefined ? "—" : Math.round(v).toLocaleString());
const KIND_LABEL: Record<string, string> = { suppliers: "Suppliers", tier2: "Tier-2 companies", countries: "Countries" };
const SS_TONE: Record<string, string> = { below: "red", ok: "green", excess: "amber", unknown: "gray" };
const SS_LABEL: Record<string, string> = { below: "below", ok: "enough", excess: "excess", unknown: "unknown" };
const LV_TONE: Record<string, string> = { high: "red", medium: "amber", low: "gray" };

export default function PlanningPage() {
  const [tab, setTab] = useState("stress");
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Planning ahead</h1>
          <p>
            Find the weak spots before something breaks: what each supplier would cost you if it went down, how much buffer stock each
            part needs, which parts most need a second source, and what past incidents teach.
          </p>
        </div>
      </div>
      <div className="filters">
        <Chips
          value={tab}
          onChange={(v) => setTab(v || "stress")}
          options={[
            { value: "stress", label: "Stress test" },
            { value: "safety", label: "Safety stock" },
            { value: "dual", label: "Dual sourcing" },
            { value: "replay", label: "Replay past incidents" },
          ]}
        />
      </div>
      {tab === "stress" && <StressTab />}
      {tab === "safety" && <SafetyTab />}
      {tab === "dual" && <DualTab />}
      {tab === "replay" && <ReplayList />}
    </>
  );
}

// ============================================================================ stress tests

function StressTab() {
  const { user } = useUser();
  const toast = useToast();
  const [kind, setKind] = useState("suppliers");
  const [days, setDays] = useState(14);
  const [picked, setPicked] = useState<string[] | null>(null);
  const [result, setResult] = useState<Any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [name, setName] = useState("");
  const { data: targets } = useLoad<Any[]>(`/api/planning/stress-tests/targets?kind=${kind}`, [kind]);
  const { data: runs, reload: reloadRuns } = useLoad<Any[]>("/api/planning/stress-tests", []);

  useEffect(() => {
    if (targets) setPicked(targets.slice(0, 10).map((t) => t.key));
  }, [targets]);

  const body = () => ({ kind, outage_days: days, targets: picked });
  const run = () => {
    setBusy(true);
    setErr(null);
    api
      .post<Any>("/api/planning/stress-tests/preview", body())
      .then(setResult)
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  const save = () =>
    api
      .post<Any>("/api/planning/stress-tests", { ...body(), name })
      .then((r) => {
        setResult(r);
        setName("");
        reloadRuns();
        toast("ok", "Stress test saved.");
      })
      .catch((e) => setErr(e.message));
  const open = (id: number) => api.get<Any>(`/api/planning/stress-tests/${id}`).then(setResult).catch((e) => setErr(e.message));
  const toggle = (k: string) => setPicked((p) => (p ?? []).includes(k) ? (p ?? []).filter((x) => x !== k) : [...(p ?? []), k]);

  return (
    <>
      <Card
        title={
          <>
            What if they went down?{" "}
            <Help text="Each target is taken down on its own for the outage length, then all of them together. A part with an approved source outside the target is covered; otherwise it runs short once its stock runs out. Same rules as a region event on the Supply Chain Map." />
          </>
        }
      >
        <div className="stress-form">
          <Field label="Take down">
            <Chips
              value={kind}
              onChange={(v) => {
                setKind(v || "suppliers");
                setResult(null);
              }}
              options={Object.entries(KIND_LABEL).map(([value, label]) => ({ value, label }))}
            />
          </Field>
          <Field label="For (days)">
            <input type="number" min={1} max={180} value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Outage days" />
          </Field>
        </div>
        {!targets ? (
          <Skeleton rows={2} />
        ) : (
          <div className="target-pick" aria-label="Targets">
            {targets.map((t) => (
              <label key={t.key} className={`lot-chip ${picked?.includes(t.key) ? "on" : ""}`} title={t.detail}>
                <input type="checkbox" checked={!!picked?.includes(t.key)} onChange={() => toggle(t.key)} />
                {t.label}
                {t.revenue_per_day ? <span className="muted small"> {money(t.revenue_per_day)}/day</span> : null}
              </label>
            ))}
          </div>
        )}
        <div className="btn-row">
          <button className="primary" disabled={busy || !picked?.length} onClick={run}>
            {busy ? "Running…" : `Run stress test (${picked?.length ?? 0})`}
          </button>
          {can(user, "analyst") && result && !result.id && (
            <>
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Name this run to save it" aria-label="Run name" />
              <button disabled={name.trim().length < 3} onClick={save}>
                Save run
              </button>
            </>
          )}
        </div>
        <ErrorBox error={err} />
      </Card>
      {result && <StressResult r={result} />}
      <Card title="Saved runs">
        {!runs ? (
          <Skeleton rows={2} />
        ) : runs.length === 0 ? (
          <p className="muted small">No saved runs yet. Save one to compare later runs against it.</p>
        ) : (
          <table className="dense">
            <thead>
              <tr>
                <th>Run</th>
                <th>What</th>
                <th>As of</th>
                <th className="num">All at once</th>
                <th>Worst on its own</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((x) => (
                <tr key={x.id} className="clickable" onClick={() => open(x.id)}>
                  <td>
                    <strong>{x.name}</strong>
                    <div className="muted small">by {x.created_by}</div>
                  </td>
                  <td className="small">
                    {x.targets} {KIND_LABEL[x.kind].toLowerCase()} × {x.outage_days} d
                  </td>
                  <td>{fmt.date(x.as_of)}</td>
                  <td className="num">{money(x.revenue_at_risk_together)}</td>
                  <td className="small">
                    {x.worst} {money(x.worst_revenue_at_risk)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function StressResult({ r }: { r: Any }) {
  const max = Math.max(1, ...r.rows.map((x: Any) => x.revenue_at_risk || 0));
  const t = r.together;
  const cmp = !!r.previous;
  return (
    <Card
      title={
        <>
          {r.name ? `${r.name}: ` : ""}
          {KIND_LABEL[r.kind]} down for {r.outage_days} days
          {r.previous && <span className="muted small"> · compared with “{r.previous.name}” ({fmt.date(r.previous.as_of)})</span>}
        </>
      }
    >
      <div className="stats">
        <Stat label="All at once: revenue at risk" value={money(t.revenue_at_risk)} sub={`${n0(t.finished_units_short)} finished units short`} tone={t.revenue_at_risk ? "red" : ""} />
        <Stat label="Parts that run short" value={t.parts_short} sub={`${t.parts_covered} of ${t.parts_affected} touched are covered`} />
        <Stat label="Customers hit" value={t.customers.length} sub={t.customers.join(", ") || "none"} />
      </div>
      <div className="table-wrap">
        <table className="dense">
          <thead>
            <tr>
              <th>#</th>
              <th>On its own</th>
              <th>Sites down</th>
              <th className="num">Parts short</th>
              <th className="num">Finished units</th>
              <th>Revenue at risk</th>
              {cmp && <th className="num">Previous run</th>}
              <th>Worst parts</th>
              <th>Customers</th>
            </tr>
          </thead>
          <tbody>
            {r.rows.map((x: Any) => (
              <tr key={x.key}>
                <td>{x.rank}</td>
                <td>
                  <strong>{x.label}</strong>
                </td>
                <td className="small">
                  {x.sites.join(", ")}
                  {x.indirect_sites.length > 0 && <div className="muted">via tier 2: {x.indirect_sites.join(", ")}</div>}
                </td>
                <td className="num">
                  {x.parts_short}
                  {x.parts_covered > 0 && <div className="muted small">{x.parts_covered} covered</div>}
                </td>
                <td className="num">{n0(x.finished_units_short)}</td>
                <td>
                  <div className="bar-cell">
                    <span className="bar" style={{ width: `${((x.revenue_at_risk || 0) / max) * 100}%` }} />
                    <span>{money(x.revenue_at_risk)}</span>
                  </div>
                </td>
                {cmp && <td className="num muted">{money(x.previous_revenue_at_risk)}</td>}
                <td className="small">
                  {x.worst.map((w: Any) => (
                    <div key={w.label}>
                      <Link to={`/parts/${w.part_id}?plant_id=${w.plant_id}`}>{w.label}</Link> {n0(w.units_short)} short
                    </div>
                  ))}
                  {x.worst.length === 0 && <span className="muted">none</span>}
                </td>
                <td className="small">{x.customers.join(", ") || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">{r.basis}</p>
    </Card>
  );
}

// ============================================================================ safety stock

function SafetyTab() {
  const { data, error } = useLoad<Any>("/api/planning/safety-stock", []);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Skeleton rows={6} />;
  return (
    <>
      <div className="stats">
        <Stat label="Below the recommended buffer" value={data.counts.below} sub="lowest stock in the next 28 days" tone={data.counts.below ? "red" : ""} />
        <Stat label="Cost to carry every buffer" value={money(data.carrying_cost_per_year)} sub="a year, at 25% of unit cost" />
        <Stat label="Cost to close the gaps" value={money(data.gap_cost_per_year)} sub="a year" />
        <Stat label="Excess stock" value={data.counts.excess} sub={data.excess_saving_per_year ? `${money(data.excess_saving_per_year)} a year to free up` : "none"} />
      </div>
      <Card
        title={
          <>
            Recommended safety stock <Help text={data.basis} />
          </>
        }
      >
        <div className="table-wrap">
          <table className="dense">
            <thead>
              <tr>
                <th>Part @ plant</th>
                <th className="num">Demand / day</th>
                <th className="num">Lead time</th>
                <th className="num">Statistical</th>
                <th>Supplier-risk buffer</th>
                <th className="num">Recommended</th>
                <th className="num">Lowest in plan</th>
                <th>Status</th>
                <th className="num">Gap</th>
                <th className="num">Carry / year</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((r: Any) => (
                <tr key={`${r.part_id}-${r.plant_id}`}>
                  <td>
                    <Link to={`/parts/${r.part_id}?plant_id=${r.plant_id}`}>{r.part_number}</Link> @ {r.plant_code} <Badge value={r.criticality} />
                    <div className="muted small">{r.service_level_pct}% service</div>
                  </td>
                  <td className="num">
                    {r.demand_per_day}
                    <div className="muted small">± {r.demand_sd}</div>
                  </td>
                  <td className="num" title={r.lead_time_basis}>
                    {r.lead_time_days ?? "—"} d<div className="muted small">± {r.lead_time_sd} d {r.lead_time_status !== "confirmed" && <Badge value={r.lead_time_status} />}</div>
                  </td>
                  <td className="num">{n0(r.statistical_units)}</td>
                  <td className="small">
                    {r.risk_days ? (
                      <>
                        <strong>
                          {r.risk_days} d · {n0(r.risk_units)}
                        </strong>
                        <div className="muted">{r.risk_basis}</div>
                      </>
                    ) : (
                      <span className="muted">{r.risk_basis}</span>
                    )}
                  </td>
                  <td className="num">
                    <strong>{n0(r.recommended_units)}</strong>
                    <div className="muted small">{r.recommended_days} d</div>
                  </td>
                  <td className="num">
                    {r.goes_short ? <span className="text-red">short</span> : n0(r.lowest_projected)}
                    <div className="muted small">{fmt.date(r.lowest_on)}</div>
                  </td>
                  <td>
                    <Badge value={SS_LABEL[r.status]} tone={SS_TONE[r.status]} />
                  </td>
                  <td className="num">{r.status === "ok" ? "—" : n0(r.gap_units)}</td>
                  <td className="num">{money(r.carrying_cost_per_year)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted small">
          “Short” means the current plan already runs out in the next 28 days: that shortage is in <Link to="/exceptions">Daily Exceptions</Link>, and the gap
          is the whole recommended buffer.
        </p>
      </Card>
    </>
  );
}

// ============================================================================ dual sourcing

function DualTab() {
  const { data, error } = useLoad<Any>("/api/planning/dual-sourcing", []);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Skeleton rows={6} />;
  return (
    <Card
      title={
        <>
          Where a second source matters most <Help text={data.basis} />
        </>
      }
    >
      {data.items.length === 0 ? (
        <Empty icon="✓" title="Every part has an independent second source" />
      ) : (
        <div className="dual-list">
          {data.items.map((r: Any) => (
            <div key={`${r.part_id}-${r.plant_id}`} className={`dual-row lv-${r.level}`}>
              <div className="dual-rank">{r.rank}</div>
              <div className="dual-main">
                <div>
                  <Link to={`/parts/${r.part_id}?plant_id=${r.plant_id}`}>
                    <strong>{r.part_number}</strong>
                  </Link>{" "}
                  @ {r.plant_code} <Badge value={r.criticality} /> <Badge value={r.level} tone={LV_TONE[r.level]} />{" "}
                  <span className="muted small">
                    {r.points} points · {money(r.revenue_per_day)}/day for {r.customers.join(", ") || "no known customer"} · today from{" "}
                    {r.sources.join(", ") || "no approved source"}
                  </span>
                </div>
                <div className="why-chips">
                  {r.why.map((w: string) => (
                    <span key={w} className="why-chip">
                      {w}
                    </span>
                  ))}
                </div>
                <ol className="steps-list small">
                  {r.steps.map((s: Any, i: number) => (
                    <li key={i} className={s.kind === "same_tier2" ? "muted" : ""}>
                      {s.kind === "same_tier2" ? "✗ " : ""}
                      {s.text}
                    </li>
                  ))}
                </ol>
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

// ============================================================================ replay

function ReplayList() {
  const { data, error } = useLoad<Any[]>("/api/planning/replays", []);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Skeleton rows={3} />;
  return (
    <Card title="Past incidents to learn from">
      {data.length === 0 ? (
        <Empty title="No incidents yet" />
      ) : (
        <table className="dense">
          <thead>
            <tr>
              <th>Incident</th>
              <th>Started</th>
              <th>Restart planned / actual</th>
              <th className="num">Scenarios</th>
              <th className="num">Decisions</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {data.map((i) => (
              <tr key={i.id}>
                <td>
                  <Link to={`/incidents/${i.id}`}>{i.title}</Link> <Badge value={i.status} />
                  <div className="muted small">{i.site_code}</div>
                </td>
                <td>{fmt.date(i.start_date)}</td>
                <td className="small">
                  {fmt.date(i.expected_restart_date)} / {i.actual_restart_date ? fmt.date(i.actual_restart_date) : <span className="muted">not recorded</span>}
                </td>
                <td className="num">{i.scenarios}</td>
                <td className="num">{i.decisions}</td>
                <td>
                  <Link className="small-btn" to={`/incidents/${i.id}/replay`}>
                    Replay
                  </Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

const hrs = (v: number | null) => (v === null || v === undefined ? "—" : v < 48 ? `${v} h` : `${Math.round(v / 24)} d`);

export function ReplayPage() {
  const { id } = useParams();
  const { user } = useUser();
  const toast = useToast();
  const { data: r, error, setData } = useLoad<Any>(`/api/incidents/${id}/replay`, [id]);
  const [dates, setDates] = useState<Record<number, string>>({});
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (r) setDates(Object.fromEntries(r.sites.map((s: Any) => [s.site_id, s.actual_restart ?? ""])));
  }, [r]);
  const save = () =>
    api
      .post<Any>(`/api/incidents/${id}/actuals`, {
        sites: Object.entries(dates).map(([site_id, d]) => ({ site_id: Number(site_id), actual_restart_date: d || null })),
      })
      .then((x) => {
        setData(x);
        setErr(null);
        toast("ok", "Actual restart saved. Replay updated.");
      })
      .catch((e) => setErr(e.message));
  if (error) return <ErrorBox error={error} />;
  if (!r) return <Skeleton rows={8} />;
  const rh = r.response_hours;
  const tg = r.targets_hours;
  const late = r.sites.map((s: Any) => s.late_days).filter((x: Any) => x !== null);
  return (
    <>
      <div className="page-head">
        <div>
          <div className="muted small">
            <Link to="/planning">Planning ahead</Link> / <Link to={`/incidents/${r.incident_id}`}>Incident #{r.incident_id}</Link> / replay
          </div>
          <h1>Replay: {r.title}</h1>
          <p>
            Started {fmt.date(r.start_date)} · <Badge value={r.status} /> · What the team planned, what really happened, and what the plan would
            have done with the real dates.
          </p>
        </div>
      </div>
      <div className="stats">
        <Stat
          label="Restart against plan"
          value={late.length ? late.map((x: number) => `${x > 0 ? "+" : ""}${x} d`).join(", ") : "—"}
          sub={late.length ? "days late (+) or early (−)" : "actual restart not recorded"}
          tone={late.some((x: number) => x > 0) ? "red" : ""}
        />
        <Stat label="First scenario" value={hrs(rh.first_scenario)} sub={`target ${tg.first_scenario} h`} tone={rh.first_scenario > tg.first_scenario ? "amber" : ""} />
        <Stat label="First decision" value={hrs(rh.first_decision)} sub={`target ${tg.first_decision} h`} tone={rh.first_decision > tg.first_decision ? "amber" : ""} />
        <Stat label="Slowest approval" value={hrs(rh.approval)} sub={`target ${tg.approval} h`} tone={rh.approval > tg.approval ? "amber" : ""} />
        <Stat label="Open to closed" value={hrs(rh.to_close)} />
      </div>
      {r.lessons.length > 0 && (
        <Card title="What we learn">
          <ul className="lessons">
            {r.lessons.map((l: string, i: number) => (
              <li key={i}>{l}</li>
            ))}
          </ul>
        </Card>
      )}
      <Card title="When did each site really restart?">
        <table className="dense">
          <thead>
            <tr>
              <th>Site</th>
              <th>Planned restart</th>
              <th>Actual restart</th>
              <th>First receipt after the outage</th>
            </tr>
          </thead>
          <tbody>
            {r.sites.map((s: Any) => (
              <tr key={s.site_id}>
                <td>
                  <strong>{s.site_code}</strong>
                </td>
                <td>{fmt.date(s.expected_restart)}</td>
                <td>
                  {can(user, "analyst") ? (
                    <input
                      type="date"
                      value={dates[s.site_id] ?? ""}
                      onChange={(e) => setDates({ ...dates, [s.site_id]: e.target.value })}
                      aria-label={`Actual restart ${s.site_code}`}
                    />
                  ) : (
                    fmt.date(s.actual_restart)
                  )}{" "}
                  {s.late_days ? <Badge value={`${s.late_days > 0 ? "+" : ""}${s.late_days} d`} tone={s.late_days > 0 ? "red" : "green"} /> : null}
                </td>
                <td className="small">{s.first_receipt_after_start ? fmt.date(s.first_receipt_after_start) : "none yet"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {can(user, "analyst") && (
          <div className="btn-row">
            <button className="primary" onClick={save}>
              Save and replay
            </button>
          </div>
        )}
        <ErrorBox error={err} />
      </Card>
      {r.parts.length === 0 ? (
        <Card title="Scenarios">
          <p className="muted small">No scenario was saved for this incident, so there is nothing to replay. The timeline is below.</p>
        </Card>
      ) : (
        r.parts.map((p: Any) => (
          <Card
            key={p.scenario_id}
            title={
              <>
                <Link to={`/parts/${p.part_id}?plant_id=${p.plant_id}`}>{p.part_number}</Link> @ {p.plant_code}{" "}
                <span className="muted small">
                  scenario #{p.scenario_id} · {p.horizon_days} days from {fmt.date(p.start_date)}
                </span>
              </>
            }
          >
            <p>
              <strong>{p.verdict}</strong>
              {p.units_avoided ? <span className="muted"> The response kept {n0(p.units_avoided)} units off the peak shortage.</span> : null}
            </p>
            <div className="table-wrap">
              <table className="dense">
                <thead>
                  <tr>
                    <th>Option</th>
                    <th className="num">Peak short · planned</th>
                    <th className="num">· with real dates</th>
                    <th className="num">Total cost · planned</th>
                    <th className="num">· with real dates</th>
                    <th>First shortage</th>
                  </tr>
                </thead>
                <tbody>
                  {p.options.map((o: Any) => (
                    <tr key={o.key} className={o.chosen ? "row-chosen" : ""}>
                      <td>
                        {o.label} {o.chosen && <Badge value="chosen" tone="blue" />}
                      </td>
                      <td className="num">{n0(o.planned_peak_backlog)}</td>
                      <td className="num">
                        <strong className={(o.replayed_peak_backlog ?? 0) > (o.planned_peak_backlog ?? 0) ? "text-red" : ""}>{n0(o.replayed_peak_backlog)}</strong>
                      </td>
                      <td className="num">{money(o.planned_total_cost)}</td>
                      <td className="num">{money(o.replayed_total_cost)}</td>
                      <td>{fmt.date(o.replayed_first_shortage)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        ))
      )}
      <Card title="Timeline">
        <ol className="timeline">
          {r.timeline.map((e: Any, i: number) => (
            <li key={i}>
              <span className="muted small">{e.at.replace("T", " ")}</span> {e.what} {e.who && <span className="muted small">· {e.who}</span>}
            </li>
          ))}
        </ol>
      </Card>
      <p className="muted small">{r.basis}</p>
    </>
  );
}
