import React, { useEffect, useMemo, useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { api, fmt, qs } from "../api";
import type { IncidentPage } from "../types";
import {
  Badge,
  Card,
  Confidence,
  DayTable,
  ErrorBox,
  Field,
  Marker,
  ProjectionChart,
  useLoad,
} from "../components";
import { can, useUser } from "../ctx";
import {
  Chips,
  Empty,
  Help,
  Pager,
  SearchBox,
  Modal,
  Skeleton,
  useDebounced,
  useSort,
  useToast,
} from "../ui";
import { DecisionActions } from "./Decisions";
import { Comments, DiscussLink, SavedViews, useParam } from "../team";
import { t } from "../i18n";
import { CustomersCard } from "./Chain";
import { IncidentBrief, SuggestedResponse } from "../assist";

/* ================================================================ list */

export default function Incidents() {
  const { user } = useUser();
  const [sp, setSp] = useSearchParams();
  const nav = useNavigate();
  const showForm = sp.get("new") === "1";
  const [q, setQ] = useParam("q");
  const [status, setStatus] = useParam("status");
  const [sort, setSort] = useParam("sort", "-id");
  const [offset, setOffset] = useState(0);
  const url = `/api/incidents${qs({ q, status, sort, limit: 25, offset })}`;
  const { data, error, reload } = useLoad<IncidentPage>(url, [url]);
  const counts = data?.counts ?? {};
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  const th = (key: string, label: string) => {
    const on = sort.replace("-", "") === key;
    const desc = sort.startsWith("-");
    return (
      <th
        className="sortable"
        aria-sort={on ? (desc ? "descending" : "ascending") : "none"}
        onClick={() => {
          setSort(on && !desc ? `-${key}` : key);
          setOffset(0);
        }}
      >
        {label}
        <span className="sort-ind">{on ? (desc ? "▼" : "▲") : "↕"}</span>
      </th>
    );
  };
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Incidents</h1>
          <p>
            Record a supplier-site disruption, see what it touches, and compare
            responses.
          </p>
        </div>
        <SavedViews page="incidents" />
        {can(user, "analyst") && (
          <button className="primary" onClick={() => setSp({ new: "1" })}>
            + Record an outage
          </button>
        )}
      </div>
      <ErrorBox error={error} />
      {total > 0 && (
        <div className="filters">
          <SearchBox value={q} onChange={(v) => { setQ(v); setOffset(0); }} placeholder="Search title, site, supplier, #id…" label="Search incidents" />
          <Chips
            value={status}
            onChange={(v) => { setStatus(v); setOffset(0); }}
            options={[
              { value: "", label: "All", count: total },
              { value: "open", label: "Open", count: counts.open ?? 0, tone: "red" },
              { value: "monitoring", label: "Monitoring", count: counts.monitoring ?? 0 },
              { value: "closed", label: "Closed", count: counts.closed ?? 0 },
            ]}
          />
        </div>
      )}
      <Card>
        {!data ? (
          <Skeleton />
        ) : total === 0 ? (
          <Empty icon="☀" title="No incidents recorded">
            When a supplier site goes down, record it to see which parts, plants
            and POs are affected.
            {can(user, "analyst") && (
              <div style={{ marginTop: 10 }}>
                <button className="primary" onClick={() => setSp({ new: "1" })}>
                  Record the first outage
                </button>
              </div>
            )}
          </Empty>
        ) : (
          <table>
            <thead>
              <tr>
                {th("id", "ID")}
                {th("title", "Title")}
                <th>Site</th>
                {th("start_date", "Start")}
                {th("expected_restart_date", "Expected restart")}
                {th("status", "Status")}
                {th("created_by", "Recorded by")}
              </tr>
            </thead>
            <tbody>
              {data.items.map((i) => (
                <tr
                  key={i.id}
                  className="clickable"
                  onClick={() => nav(`/incidents/${i.id}`)}
                >
                  <td>#{i.id}</td>
                  <td>
                    <Link to={`/incidents/${i.id}`}>{i.title}</Link>
                  </td>
                  <td>
                    {i.site_code} <span className="muted">{i.supplier}</span>
                  </td>
                  <td>{fmt.date(i.start_date)}</td>
                  <td>
                    {i.expected_restart_date ? (
                      fmt.date(i.expected_restart_date)
                    ) : (
                      <Badge value="unknown" />
                    )}
                  </td>
                  <td>
                    <Badge value={i.status} />
                  </td>
                  <td>{i.created_by}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {data && total > 0 && data.items.length === 0 && <Empty title="No incidents match">Try fewer words or another status.</Empty>}
        {data && <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />}
      </Card>
      {showForm && (
        <NewIncident
          onClose={() => setSp({})}
          onCreated={(id) => {
            reload();
            nav(`/incidents/${id}`);
          }}
        />
      )}
    </>
  );
}

function NewIncident({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (id: number) => void;
}) {
  const { meta, refresh } = useUser();
  const toast = useToast();
  const [form, setForm] = useState<any>({
    site_id: "",
    title: "",
    incident_type: "site_outage",
    start_date: meta.today,
    expected_restart_date: "",
    restart_to_ship_days: 2,
    capacity_pct: 0,
    notes: "",
  });
  const [extra, setExtra] = useState<any[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: string, v: any) => setForm((f: any) => ({ ...f, [k]: v }));
  const setX = (i: number, k: string, v: any) =>
    setExtra((xs) => xs.map((x, j) => (j === i ? { ...x, [k]: v } : x)));
  const site = meta.sites.find(
    (s: any) => String(s.id) === String(form.site_id),
  );
  const chosen = new Set([
    String(form.site_id),
    ...extra.map((x) => String(x.site_id)),
  ]);
  const valid =
    form.site_id &&
    form.title.trim().length >= 3 &&
    extra.every((x) => x.site_id);
  const submit = async () => {
    setErr(null);
    try {
      const inc = await api.post("/api/incidents", {
        ...form,
        site_id: Number(form.site_id),
        expected_restart_date: form.expected_restart_date || null,
        restart_to_ship_days: Number(form.restart_to_ship_days),
        capacity_pct: Number(form.capacity_pct) || 0,
        extra_sites: extra.map((x) => ({
          site_id: Number(x.site_id),
          expected_restart_date: x.expected_restart_date || null,
          restart_to_ship_days: Number(x.restart_to_ship_days) || 0,
          capacity_pct: Number(x.capacity_pct) || 0,
        })),
      });
      toast(
        "ok",
        `Incident #${inc.id} recorded. Review the affected parts below.`,
      );
      refresh();
      onCreated(inc.id);
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const siteOptions = (current: string) =>
    meta.sites
      .filter((s: any) => String(s.id) === current || !chosen.has(String(s.id)))
      .map((s: any) => (
        <option key={s.id} value={s.id}>
          {s.code} — {s.name}
        </option>
      ));
  return (
    <Modal
      title="Record a supplier outage"
      width={720}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!valid} onClick={submit}>
            Record outage
          </button>
        </>
      }
    >
      <div className="form-row">
        <Field label="Supplier site *">
          <select
            value={form.site_id}
            onChange={(e) => {
              set("site_id", e.target.value);
              const s = meta.sites.find(
                (x: any) => String(x.id) === e.target.value,
              );
              if (s && !form.title) set("title", `${s.name} outage`);
            }}
            aria-label="Supplier site"
            autoFocus
          >
            <option value="">Select site…</option>
            {siteOptions(String(form.site_id))}
          </select>
        </Field>
        <Field label="Type">
          <select
            value={form.incident_type}
            onChange={(e) => set("incident_type", e.target.value)}
          >
            <option value="site_outage">Site outage</option>
            <option value="quality_hold">Quality hold</option>
            <option value="logistics">Logistics disruption</option>
          </select>
        </Field>
      </div>
      {site && (
        <p className="small muted" style={{ marginTop: -4 }}>
          {site.supplier} · {site.city}, {site.country}
        </p>
      )}
      <Field label="Title *">
        <input
          value={form.title}
          onChange={(e) => set("title", e.target.value)}
          aria-label="Title"
          placeholder="e.g. Fire at press line 3"
        />
      </Field>
      <div className="form-row" style={{ marginTop: 10 }}>
        <Field label="Outage start">
          <input
            type="date"
            value={form.start_date}
            onChange={(e) => set("start_date", e.target.value)}
            aria-label="Outage start"
          />
        </Field>
        <Field label="Expected site restart" hint="Leave blank if unknown">
          <input
            type="date"
            value={form.expected_restart_date}
            min={form.start_date}
            onChange={(e) => set("expected_restart_date", e.target.value)}
            aria-label="Expected restart"
          />
        </Field>
        <Field
          label="Restart → ship (days)"
          hint={
            <>
              Production after restart <Help term="restart" />
            </>
          }
        >
          <input
            type="number"
            min={0}
            style={{ width: 90 }}
            value={form.restart_to_ship_days}
            onChange={(e) => set("restart_to_ship_days", e.target.value)}
          />
        </Field>
      </div>
      <Field
        label={
          <>
            Still shipping:{" "}
            <strong>
              {Number(form.capacity_pct)
                ? `${form.capacity_pct}% of normal`
                : "nothing (fully down)"}
            </strong>{" "}
            <Help term="partial" />
          </>
        }
      >
        <div className="range-row">
          <input
            type="range"
            min={0}
            max={90}
            step={5}
            value={form.capacity_pct}
            onChange={(e) => set("capacity_pct", Number(e.target.value))}
            aria-label="Capacity still shipping"
          />
        </div>
      </Field>

      <div className="subsection">
        <div className="subsection-head">
          <strong>Other sites hit by the same event</strong>
          <span className="muted small">
            e.g. a regional storm or power cut. Each site can restart on its own
            date.
          </span>
        </div>
        {extra.map((x, i) => (
          <div key={i} className="form-row extra-site">
            <Field label="Site">
              <select
                value={x.site_id}
                onChange={(e) => setX(i, "site_id", e.target.value)}
                aria-label={`Extra site ${i + 1}`}
              >
                <option value="">Select site…</option>
                {siteOptions(String(x.site_id))}
              </select>
            </Field>
            <Field label="Restart">
              <input
                type="date"
                value={x.expected_restart_date}
                min={form.start_date}
                onChange={(e) =>
                  setX(i, "expected_restart_date", e.target.value)
                }
                aria-label={`Extra site ${i + 1} restart`}
              />
            </Field>
            <Field label="Ship days">
              <input
                type="number"
                min={0}
                style={{ width: 70 }}
                value={x.restart_to_ship_days}
                onChange={(e) =>
                  setX(i, "restart_to_ship_days", e.target.value)
                }
              />
            </Field>
            <Field label="Still shipping %">
              <input
                type="number"
                min={0}
                max={90}
                step={5}
                style={{ width: 80 }}
                value={x.capacity_pct}
                onChange={(e) => setX(i, "capacity_pct", e.target.value)}
                aria-label={`Extra site ${i + 1} capacity`}
              />
            </Field>
            <button
              className="icon-btn"
              onClick={() => setExtra((xs) => xs.filter((_, j) => j !== i))}
              aria-label="Remove site"
              title="Remove site"
            >
              ×
            </button>
          </div>
        ))}
        <button
          className="link-btn"
          onClick={() =>
            setExtra((xs) => [
              ...xs,
              {
                site_id: "",
                expected_restart_date: form.expected_restart_date,
                restart_to_ship_days: 2,
                capacity_pct: 0,
              },
            ])
          }
        >
          + Add another site
        </button>
      </div>

      <Field label="Supporting notes">
        <textarea
          value={form.notes}
          onChange={(e) => set("notes", e.target.value)}
          aria-label="Notes"
          placeholder="Source of information, contacts, what the supplier said…"
        />
      </Field>
      <ErrorBox error={err} />
    </Modal>
  );
}

/* ================================================================ detail */

const COLORS = { normal: "#2e7d4f", outage: "#c0392b", alternate: "#1f5fbf" };

export function IncidentDetail() {
  const { id } = useParams();
  const { user, refresh } = useUser();
  const toast = useToast();
  const { data: inc, error, reload } = useLoad<any>(`/api/incidents/${id}`);
  const [sel, setSel] = useState<any>(null);
  const [saved, setSaved] = useState<any>(null); // a saved scenario opened from history
  const [sources, setSources] = useState<any[]>([]);
  useEffect(() => {
    api.get<any[]>("/api/sources").then(setSources);
  }, []);
  useEffect(() => {
    if (inc && !sel && inc.impact.affected.length)
      setSel(inc.impact.affected[0]);
  }, [inc, sel]);

  if (error) return <ErrorBox error={error} />;
  if (!inc) return <Skeleton rows={10} />;

  const updateStatus = async (status: string) => {
    try {
      await api.patch(`/api/incidents/${id}`, { status });
      toast("ok", `Incident marked ${status}`);
      reload();
      refresh();
    } catch (e: any) {
      toast("error", e.message);
    }
  };
  const decisions = inc.decisions;
  const steps = [
    { label: "Outage recorded", done: true },
    { label: "Review impact", done: !!sel },
    { label: "Compare responses", done: inc.scenarios.length > 0 },
    { label: "Record decision", done: decisions.length > 0 },
    {
      label: "Verify closure",
      done: decisions.some((d: any) => d.status === "verified"),
    },
  ];
  const current = steps.findIndex((s) => !s.done);
  return (
    <>
      <div className="page-head">
        <div>
          <div className="muted small">
            <Link to="/incidents">Incidents</Link> / #{inc.id}
          </div>
          <h1>{inc.title}</h1>
          <p>
            <strong>{inc.site_code}</strong> — {inc.site_name} ({inc.supplier})
            · {inc.incident_type.replace("_", " ")} · from{" "}
            {fmt.date(inc.start_date)} · restart{" "}
            {inc.expected_restart_date ? (
              fmt.date(inc.expected_restart_date)
            ) : (
              <Badge value="unknown" />
            )}{" "}
            · restart→ship {inc.restart_to_ship_days} d
            {inc.capacity_pct ? (
              <>
                {" "}
                ·{" "}
                <Badge
                  value={`still shipping ${inc.capacity_pct}%`}
                  tone="amber"
                />
              </>
            ) : null}{" "}
            · by {inc.created_by}
          </p>
          {inc.sites?.length > 1 && (
            <div className="site-strip">
              <span className="muted small">{inc.sites.length} sites hit:</span>
              {inc.sites.map((x: any) => (
                <span key={x.site_id} className="site-pill">
                  <strong>{x.site_code}</strong>{" "}
                  {x.capacity_pct ? `${x.capacity_pct}% shipping` : "down"} ·
                  restart{" "}
                  {x.expected_restart_date
                    ? fmt.date(x.expected_restart_date)
                    : "unknown"}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="btn-row">
          <Link className="small-btn" to={`/incidents/${inc.id}/replay`}>
            Replay
          </Link>
          {can(user, "analyst") ? (
            <select
              value={inc.status}
              onChange={(e) => updateStatus(e.target.value)}
              aria-label="Incident status"
            >
              <option value="open">Status: open</option>
              <option value="monitoring">Status: monitoring</option>
              <option value="closed">Status: closed</option>
            </select>
          ) : (
            <Badge value={inc.status} />
          )}
        </div>
      </div>
      <div className="stepper">
        {steps.map((s, i) => (
          <div
            key={s.label}
            className={`step ${s.done ? "done" : ""} ${i === current ? "current" : ""}`}
          >
            <span className="num">{s.done ? "✓" : i + 1}</span>
            {s.label}
          </div>
        ))}
      </div>
      {inc.notes && (
        <div className="note pre" style={{ marginBottom: 12 }}>
          {inc.notes}
        </div>
      )}
      <IncidentBrief
        id={inc.id}
        version={`${inc.status}:${inc.decisions.map((d: any) => d.status).join(",")}:${inc.expected_restart_date}:${inc.notes}`}
      />

      <Card
        title={
          <>
            Affected parts &amp; plants{" "}
            <span className="muted small" style={{ fontWeight: 400 }}>
              {fmt.plural(inc.impact.parts.length, "part")} · {fmt.plural(inc.impact.plants.length, "plant")} · {fmt.plural(inc.impact.open_po_line_count, "open PO line")} from{" "}
              {inc.sites?.length > 1 ? "these sites" : "this site"} — click a
              row to analyse it
            </span>
          </>
        }
      >
        {inc.impact.affected.length === 0 ? (
          <Empty title="No approved sources at this site">
            Nothing in the approved source list depends on this site.
          </Empty>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Part</th>
                  <th>Plant</th>
                  <th className="num">
                    Usable stock <Help term="usable" />
                  </th>
                  <th>Backup options</th>
                  <th>
                    Open PO lines from{" "}
                    {inc.sites?.length > 1 ? "hit sites" : "this site"}
                  </th>
                  <th>Buyer</th>
                </tr>
              </thead>
              <tbody>
                {inc.impact.affected.map((a: any) => (
                  <tr
                    key={a.source_id}
                    className={`clickable ${sel?.source_id === a.source_id ? "selected" : ""}`}
                    onClick={() => {
                      setSel(a);
                      setSaved(null);
                    }}
                  >
                    <td>
                      <strong>{a.part_number}</strong>{" "}
                      <Badge value={a.criticality} title="Part criticality" />
                      <div className="muted small">{a.description}</div>
                    </td>
                    <td>
                      {a.plant_code}{" "}
                      <span className="muted small">({a.role})</span>
                      {a.hit_sites?.length > 1 && (
                        <div className="small">
                          <Badge
                            value={`${a.hit_sites.join(" + ")} both hit`}
                            tone="red"
                          />
                        </div>
                      )}
                    </td>
                    <td className="num">
                      {a.usable_stock === null ? (
                        <Badge value="unknown" />
                      ) : (
                        fmt.n(a.usable_stock)
                      )}
                      <div className="muted small">
                        {a.inventory_as_of &&
                          `as of ${fmt.date(a.inventory_as_of)}`}
                      </div>
                      {a.held_qty > 0 && (
                        <Badge
                          value={`${fmt.n(a.held_qty)} on hold`}
                          tone="amber"
                          title="Held or quarantined lots: not counted as usable, can be released as a response"
                        />
                      )}
                    </td>
                    <td>
                      {a.single_sourced ? (
                        <Badge value="single-sourced" tone="red" />
                      ) : (
                        a.alternates.map((x: any) => (
                          <div key={x.source_id}>
                            {x.site_code} <Badge value={x.approval_status} />
                            {x.incomplete.length > 0 && (
                              <Badge
                                value={`missing ${x.incomplete.length}`}
                                tone="amber"
                                title={x.incomplete.join(", ")}
                              />
                            )}
                          </div>
                        ))
                      )}
                    </td>
                    <td className="small">
                      {a.open_po_lines.map((p: any) => (
                        <div key={p.id}>
                          {p.ref}: {fmt.n(p.qty)} {p.uom} ·{" "}
                          {fmt.date(p.commit_date)}{" "}
                          {p.in_transit && (
                            <Badge value="in transit" tone="blue" />
                          )}
                          {!p.confirmed && (
                            <Badge value="unconfirmed" tone="amber" />
                          )}
                        </div>
                      ))}
                    </td>
                    <td>{a.buyer}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {inc.customer_impact && inc.impact.affected.length > 0 && (
        <CustomersCard
          d={inc.customer_impact}
          title={`Customers hit if nothing is done (${inc.customer_impact.horizon_days} days)`}
          empty="If nothing is done, stock and unaffected supply still cover every product over the horizon."
        />
      )}

      {sel && !saved && inc.status !== "closed" && (
        <SuggestedResponse
          key={`s-${sel.source_id}`}
          inc={inc}
          sel={sel}
          onSaved={(sc) => {
            reload();
            setSaved(sc);
          }}
        />
      )}
      {sel && !saved && (
        <ScenarioWorkbench
          key={sel.source_id}
          inc={inc}
          sel={sel}
          sources={sources.filter(
            (s) =>
              s.part_id === sel.part_id &&
              s.plant_id === sel.plant_id &&
              !(inc.sites ?? [{ site_code: inc.site_code }]).some(
                (x: any) => x.site_code === s.site_code,
              ),
          )}
          onSaved={() => {
            reload();
            refresh();
          }}
        />
      )}
      {saved && (
        <>
          <div className="note" style={{ marginBottom: 10 }}>
            Viewing saved scenario #{saved.id} (frozen inputs).{" "}
            <a onClick={() => setSaved(null)}>Back to live what-if →</a>
          </div>
          <ScenarioResult
            sc={saved}
            inc={inc}
            onDecided={() => {
              reload();
              refresh();
            }}
          />
        </>
      )}

      <Card title="Saved scenarios">
        {inc.scenarios.length === 0 ? (
          <p className="muted">
            None yet. Save a what-if above to keep its inputs and result for
            others.
          </p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Part / plant</th>
                <th>Horizon</th>
                <th>Outage first shortage</th>
                <th className="num">Outage backlog</th>
                <th className="num">Best option</th>
                <th>Confidence</th>
                <th>Saved by</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {inc.scenarios.map((s: any) => (
                <tr key={s.id}>
                  <td>#{s.id}</td>
                  <td>
                    {s.part_number} @ {s.plant_code}
                  </td>
                  <td>{s.horizon_days} d</td>
                  <td>{fmt.date(s.outage_first_shortage)}</td>
                  <td className="num">{fmt.n(s.outage_backlog)}</td>
                  <td className="num">
                    {s.best && s.best !== "outage" ? (
                      <>
                        {fmt.n(
                          s.best === "plan"
                            ? s.plan_backlog
                            : s.alternate_backlog,
                        )}{" "}
                        <span className="muted small">
                          {s.best === "plan"
                            ? "combined plan"
                            : (s.responses?.[Number(s.best.slice(1))] ?? "")}
                        </span>
                      </>
                    ) : s.best === "outage" ? (
                      <span className="muted small">do nothing</span>
                    ) : (
                      fmt.n(s.alternate_backlog)
                    )}
                  </td>
                  <td>
                    <Badge value={s.confidence} />
                  </td>
                  <td>
                    {s.created_by}{" "}
                    <span className="muted small">{fmt.dt(s.created_at)}</span>
                  </td>
                  <td>
                    <button
                      onClick={() =>
                        api.get(`/api/scenarios/${s.id}`).then((r) => {
                          setSaved(r);
                        })
                      }
                    >
                      Open
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      <Card title="Decisions">
        <DecisionTable
          rows={decisions}
          onChange={() => {
            reload();
            refresh();
          }}
        />
      </Card>

      <div id="discussion">
        <Card title={t("c.title")}>
          <Comments entity="incident" id={inc.id} />
        </Card>
      </div>
    </>
  );
}

/* ================================================================ live what-if */

const RESP_COLORS = [
  "#1f5fbf",
  "#7b3fbf",
  "#b8860b",
  "#0e7c86",
  "#a33a7a",
  "#5a6b00",
];
const PLAN_COLOR = "var(--ink)"; // follows the theme
const RESP_TYPE_LABEL: Record<string, string> = {
  alternate: "Alternate source",
  transfer: "Plant transfer",
  expedite: "Expedite a PO",
  lot_release: "Release a held lot",
};
const OPTION_FOR: Record<string, string> = {
  alternate: "alternate_source",
  transfer: "transfer",
  expedite: "expedite",
  lot_release: "other",
};

function ScenarioWorkbench({ inc, sel, sources, onSaved }: any) {
  const { user, meta } = useUser();
  const toast = useToast();
  const canEdit = can(user, "analyst");
  const [horizon, setHorizon] = useState(12);
  const [startDate, setStartDate] = useState(meta.today);
  const [altId, setAltId] = useState<string>("");
  const [qty, setQty] = useState<string>("");
  const [arrival, setArrival] = useState("");
  const [restore, setRestore] = useState<Record<string, string>>({});
  const [reschedule, setReschedule] = useState(false);
  const [extras, setExtras] = useState<any[]>([]);
  const [rate, setRate] = useState<string>("");
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [savedSc, setSavedSc] = useState<any>(null);
  const [part, setPart] = useState<any>(null);
  const inTransit = sel.open_po_lines.filter((p: any) => p.in_transit);
  const hitSites = new Set(
    (inc.sites ?? [{ site_code: inc.site_code }]).map((s: any) => s.site_code),
  );

  useEffect(() => {
    api
      .get<any>(`/api/parts/${sel.part_id}?plant_id=${sel.plant_id}`)
      .then(setPart);
  }, [sel.part_id, sel.plant_id]);
  useEffect(() => {
    if (!altId && sources.length)
      setAltId(
        String(
          sources.find((s: any) => s.approval_status === "approved")?.id ?? "",
        ),
      );
  }, [sources, altId]);

  const ready = (x: any) =>
    x.type === "alternate"
      ? !!x.source_id
      : x.type === "transfer"
        ? !!x.from_plant_id
        : x.type === "expedite"
          ? !!x.po_line_id && !!x.new_dock_date
          : !!x.lot_id;
  const num = (v: any) =>
    v === "" || v === null || v === undefined ? null : Number(v);
  const body = {
    part_id: sel.part_id,
    plant_id: sel.plant_id,
    horizon_days: Number(horizon) || 1,
    start_date: startDate,
    alternate_source_id: altId ? Number(altId) : null,
    requested_qty: qty ? Number(qty) : null,
    arrival_date: arrival || null,
    restored_receipts: Object.entries(restore).map(([ref, reason]) => ({
      ref,
      reason,
    })),
    reschedule_blocked_to_recovery: reschedule,
    shortage_cost_per_unit_day: num(rate),
    responses: extras.filter(ready).map((x) => {
      if (x.type === "alternate")
        return {
          type: "alternate",
          source_id: Number(x.source_id),
          qty: num(x.qty),
        };
      if (x.type === "transfer")
        return {
          type: "transfer",
          from_plant_id: Number(x.from_plant_id),
          qty: num(x.qty),
          transfer_days: num(x.transfer_days),
          freight_cost: num(x.freight_cost),
        };
      if (x.type === "expedite")
        return {
          type: "expedite",
          po_line_id: Number(x.po_line_id),
          new_dock_date: x.new_dock_date,
          cost: num(x.cost),
        };
      return {
        type: "lot_release",
        lot_id: Number(x.lot_id),
        release_date: x.release_date || null,
        reason: x.reason,
        cost: num(x.cost),
      };
    }),
  };
  const key = JSON.stringify(body);
  const debounced = useDebounced(key, 300);
  useEffect(() => {
    let live = true;
    setBusy(true);
    api
      .post(`/api/incidents/${inc.id}/scenarios/preview`, JSON.parse(debounced))
      .then((r) => live && (setResult(r), setErr(null), setSavedSc(null)))
      .catch((e) => live && setErr(e.message))
      .finally(() => live && setBusy(false));
    return () => {
      live = false;
    };
    // first render runs immediately; later changes go through the debounce
  }, [debounced, inc.id]);

  const missingReasons = Object.entries(restore)
    .filter(([, r]) => !r.trim())
    .map(([ref]) => ref);
  const save = async () => {
    try {
      const sc = await api.post(`/api/incidents/${inc.id}/scenarios`, body);
      setSavedSc(sc);
      toast(
        "ok",
        `Scenario #${sc.id} saved with its inputs frozen. You can now record a decision.`,
      );
      onSaved();
    } catch (e: any) {
      toast("error", e.message);
    }
  };

  const alt = result?.results?.alternate;
  const outageBacklog = result?.results?.outage?.ending_backlog ?? 0;
  const qtyMax = Math.max(
    100,
    Math.ceil(
      Math.max(outageBacklog * 1.5, alt?.capacity_available ?? 0) / 50,
    ) * 50,
  );
  const shownQty = qty !== "" ? Number(qty) : (alt?.requested_qty ?? 0);
  const altSrc = sources.find((s: any) => String(s.id) === altId);

  const addResp = (type: string) => {
    const base: any = { type };
    if (type === "transfer")
      Object.assign(base, {
        from_plant_id: String(
          meta.plants.find((p: any) => p.id !== sel.plant_id)?.id ?? "",
        ),
        qty: "",
        transfer_days: 2,
        freight_cost: "",
      });
    if (type === "alternate")
      Object.assign(base, {
        source_id: String(
          sources.find((s: any) => String(s.id) !== altId)?.id ?? "",
        ),
        qty: "",
      });
    if (type === "expedite")
      Object.assign(base, { po_line_id: "", new_dock_date: "", cost: "" });
    if (type === "lot_release") {
      const l = part?.lots?.[0];
      Object.assign(base, {
        lot_id: l ? String(l.id) : "",
        release_date: l?.expected_release_date ?? "",
        reason: "",
        cost: "",
      });
    }
    setExtras((xs) => [...xs, base]);
  };
  const setE = (i: number, k: string, v: any) =>
    setExtras((xs) => xs.map((x, j) => (j === i ? { ...x, [k]: v } : x)));
  const openPOs = (part?.po_lines ?? []).filter(
    (p: any) => p.status === "open" && !hitSites.has(p.site_code),
  );
  // response index in the result: the alternate card (if any) is r0, then the extras that are complete
  const resultFor = (i: number) => {
    if (!ready(extras[i])) return null;
    const n = (altId ? 1 : 0) + extras.slice(0, i).filter(ready).length;
    return result?.results?.responses?.[n];
  };

  return (
    <>
      <h2>
        What-if: {sel.part_number} at {sel.plant_code}{" "}
        <span className={`live ${busy ? "busy" : ""}`}>
          <span className="dot" />{" "}
          {busy
            ? "recalculating…"
            : "live preview — nothing is saved until you click Save"}
        </span>
      </h2>
      <Card>
        <div className="controls">
          <Field label="Day 1">
            <input
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              aria-label="Day 1"
            />
          </Field>
          <Field label={`Horizon: ${horizon} days`}>
            <div className="range-row">
              <input
                type="range"
                min={7}
                max={42}
                value={horizon}
                onChange={(e) => setHorizon(Number(e.target.value))}
                aria-label="Horizon"
              />
            </div>
          </Field>
          <Field
            label={
              <>
                Cost of being short, $/unit/day <Help term="shortageCost" />
              </>
            }
            hint={
              part?.part?.shortage_cost_per_unit_day != null
                ? `Blank = part setting (${fmt.money(part.part.shortage_cost_per_unit_day)})`
                : "Not set on the part: costs can't be compared"
            }
          >
            <input
              type="number"
              min={0}
              step={1}
              style={{ width: 110 }}
              value={rate}
              placeholder={part?.part?.shortage_cost_per_unit_day ?? "unknown"}
              onChange={(e) => setRate(e.target.value)}
              aria-label="Cost of being short"
            />
          </Field>
        </div>
        <div style={{ marginTop: 12 }}>
          <div className="field">
            <span>Main backup source</span>
          </div>
          <div className="alt-cards" style={{ marginTop: 4 }}>
            <button
              className={`alt-card ${!altId ? "on" : ""}`}
              onClick={() => setAltId("")}
            >
              <strong>None</strong>
              <div className="muted small">No alternate source</div>
            </button>
            {sources.map((s: any) => (
              <button
                key={s.id}
                className={`alt-card ${altId === String(s.id) ? "on" : ""}`}
                onClick={() => setAltId(String(s.id))}
              >
                <strong>{s.site_code}</strong>{" "}
                <Badge value={s.approval_status} />
                <div className="muted small">{s.supplier}</div>
                <div className="small">
                  {s.premium_per_unit !== null
                    ? `+${fmt.money(s.premium_per_unit)}/unit`
                    : "premium unknown"}{" "}
                  ·{" "}
                  {s.pool
                    ? `${fmt.n(s.pool.available)} free capacity`
                    : "capacity unknown"}
                </div>
                {(s.min_order_qty || s.order_multiple) && (
                  <div className="small muted">
                    {s.min_order_qty ? `MOQ ${fmt.n(s.min_order_qty)}` : ""}
                    {s.min_order_qty && s.order_multiple ? " · " : ""}
                    {s.order_multiple
                      ? `multiples of ${fmt.n(s.order_multiple)}`
                      : ""}
                  </div>
                )}
                {s.closures?.length > 0 && (
                  <Badge
                    value={`closed ${fmt.date(s.closures[0].start)}–${fmt.date(s.closures[0].end)}`}
                    tone="amber"
                    title={s.closures
                      .map(
                        (c: any) => `${c.start} → ${c.end} ${c.reason ?? ""}`,
                      )
                      .join("\n")}
                  />
                )}
                {s.incomplete.length > 0 && (
                  <Badge
                    value={`missing ${fmt.plural(s.incomplete.length, "input")}`}
                    tone="amber"
                    title={s.incomplete.join(", ")}
                  />
                )}
              </button>
            ))}
            {sources.length === 0 && (
              <span className="muted small">
                No alternate source on record for this part at this plant.
              </span>
            )}
          </div>
        </div>
        {altId && (
          <div className="controls" style={{ marginTop: 12 }}>
            <Field
              label={`Requested quantity: ${fmt.n(shownQty)} ${qty === "" ? "(auto = outage backlog)" : ""}`}
            >
              <div className="range-row" style={{ minWidth: 380 }}>
                <input
                  type="range"
                  min={0}
                  max={qtyMax}
                  step={altSrc?.order_multiple || 10}
                  value={shownQty}
                  onChange={(e) => setQty(e.target.value)}
                  aria-label="Requested quantity"
                />
                <input
                  type="number"
                  value={shownQty}
                  onChange={(e) => setQty(e.target.value)}
                  aria-label="Requested quantity value"
                />
                {qty !== "" && <button onClick={() => setQty("")}>Auto</button>}
              </div>
            </Field>
            <Field
              label="Arrival override"
              hint="Blank = lead times + supplier calendar"
            >
              <input
                type="date"
                value={arrival}
                onChange={(e) => setArrival(e.target.value)}
                aria-label="Arrival override"
              />
            </Field>
          </div>
        )}

        <div className="subsection">
          <div className="subsection-head">
            <strong>Add more responses</strong>
            <span className="muted small">
              Each is shown on its own and, with two or more, together as a
              combined plan. <Help term="plan" />
            </span>
          </div>
          {extras.map((x, i) => {
            const res = resultFor(i);
            return (
              <div
                key={i}
                className="resp-row"
                style={{
                  borderLeftColor:
                    RESP_COLORS[((altId ? 1 : 0) + i) % RESP_COLORS.length],
                }}
              >
                <div className="resp-type">{RESP_TYPE_LABEL[x.type]}</div>
                {x.type === "alternate" && (
                  <>
                    <Field label="Source">
                      <select
                        value={x.source_id}
                        onChange={(e) => setE(i, "source_id", e.target.value)}
                        aria-label={`Response ${i + 1} source`}
                      >
                        <option value="">Select…</option>
                        {sources.map((s: any) => (
                          <option key={s.id} value={s.id}>
                            {s.site_code} ({s.approval_status})
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Qty" hint="Blank = outage backlog">
                      <input
                        type="number"
                        min={0}
                        style={{ width: 90 }}
                        value={x.qty}
                        onChange={(e) => setE(i, "qty", e.target.value)}
                      />
                    </Field>
                  </>
                )}
                {x.type === "transfer" && (
                  <>
                    <Field label="From plant">
                      <select
                        value={x.from_plant_id}
                        onChange={(e) =>
                          setE(i, "from_plant_id", e.target.value)
                        }
                        aria-label={`Response ${i + 1} from plant`}
                      >
                        {meta.plants
                          .filter((p: any) => p.id !== sel.plant_id)
                          .map((p: any) => (
                            <option key={p.id} value={p.id}>
                              {p.code} — {p.name}
                            </option>
                          ))}
                      </select>
                    </Field>
                    <Field label="Qty" hint="Blank = outage backlog">
                      <input
                        type="number"
                        min={0}
                        style={{ width: 90 }}
                        value={x.qty}
                        onChange={(e) => setE(i, "qty", e.target.value)}
                        aria-label={`Response ${i + 1} qty`}
                      />
                    </Field>
                    <Field label="Days in transit">
                      <input
                        type="number"
                        min={0}
                        style={{ width: 70 }}
                        value={x.transfer_days}
                        onChange={(e) =>
                          setE(i, "transfer_days", e.target.value)
                        }
                      />
                    </Field>
                    <Field label="Freight $">
                      <input
                        type="number"
                        min={0}
                        style={{ width: 90 }}
                        value={x.freight_cost}
                        onChange={(e) =>
                          setE(i, "freight_cost", e.target.value)
                        }
                      />
                    </Field>
                  </>
                )}
                {x.type === "expedite" && (
                  <>
                    <Field label="PO line">
                      <select
                        value={x.po_line_id}
                        onChange={(e) => setE(i, "po_line_id", e.target.value)}
                        aria-label={`Response ${i + 1} PO line`}
                      >
                        <option value="">
                          {openPOs.length
                            ? "Select…"
                            : "No open PO from a working site"}
                        </option>
                        {openPOs.map((p: any) => (
                          <option key={p.id} value={p.id}>
                            {p.ref} · {fmt.n(p.qty)} {p.uom} · dock{" "}
                            {p.commit_date} · {p.site_code}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="New dock date">
                      <input
                        type="date"
                        value={x.new_dock_date}
                        onChange={(e) =>
                          setE(i, "new_dock_date", e.target.value)
                        }
                        aria-label={`Response ${i + 1} new dock date`}
                      />
                    </Field>
                    <Field label="Expedite cost $">
                      <input
                        type="number"
                        min={0}
                        style={{ width: 90 }}
                        value={x.cost}
                        onChange={(e) => setE(i, "cost", e.target.value)}
                      />
                    </Field>
                  </>
                )}
                {x.type === "lot_release" && (
                  <>
                    <Field label="Held lot">
                      <select
                        value={x.lot_id}
                        onChange={(e) => {
                          const l = part?.lots?.find(
                            (y: any) => String(y.id) === e.target.value,
                          );
                          setE(i, "lot_id", e.target.value);
                          setE(
                            i,
                            "release_date",
                            l?.expected_release_date ?? "",
                          );
                        }}
                        aria-label={`Response ${i + 1} lot`}
                      >
                        <option value="">
                          {part?.lots?.length
                            ? "Select…"
                            : "No held lots at this plant"}
                        </option>
                        {(part?.lots ?? []).map((l: any) => (
                          <option key={l.id} value={l.id}>
                            {l.lot_number} · {fmt.n(l.qty)} ·{" "}
                            {l.hold_reason ?? l.status}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field
                      label="Release date"
                      hint="Blank = expected date on the lot"
                    >
                      <input
                        type="date"
                        value={x.release_date}
                        onChange={(e) =>
                          setE(i, "release_date", e.target.value)
                        }
                      />
                    </Field>
                    <Field label="Why it can be released">
                      <input
                        value={x.reason}
                        onChange={(e) => setE(i, "reason", e.target.value)}
                        placeholder="e.g. re-check booked"
                      />
                    </Field>
                  </>
                )}
                <button
                  className="icon-btn"
                  onClick={() =>
                    setExtras((xs) => xs.filter((_, j) => j !== i))
                  }
                  aria-label="Remove response"
                  title="Remove response"
                >
                  ×
                </button>
                {res?.error && (
                  <div className="error-box resp-msg">{res.error}</div>
                )}
                {res && !res.error && (
                  <div className="resp-msg small">
                    → {fmt.n(res.usable_qty)} usable{" "}
                    {res.arrival_date
                      ? `from ${fmt.date(res.arrival_date)}`
                      : ""}{" "}
                    · backlog {fmt.n(res.ending_backlog)}
                    {[...(res.limited_by ?? []), ...(res.flags ?? [])].map(
                      (f: string) => (
                        <div key={f} className="muted">
                          ⚠ {f}
                        </div>
                      ),
                    )}
                  </div>
                )}
              </div>
            );
          })}
          <div className="form-row" style={{ marginBottom: 0 }}>
            {(
              ["transfer", "expedite", "lot_release", "alternate"] as const
            ).map((t) => (
              <button
                key={t}
                onClick={() => addResp(t)}
                disabled={extras.length >= 7}
              >
                + {RESP_TYPE_LABEL[t]}
              </button>
            ))}
          </div>
        </div>

        {inTransit.length > 0 && (
          <div className="note" style={{ marginTop: 12 }}>
            <strong>In-transit shipments from this site</strong> are blocked by
            default. Restore one only if you verified it is unaffected — a
            reason is required to save.
            {inTransit.map((p: any) => (
              <div
                key={p.id}
                className="form-row"
                style={{ marginTop: 6, marginBottom: 0 }}
              >
                <label>
                  <input
                    type="checkbox"
                    checked={restore[p.ref] !== undefined}
                    onChange={(e) =>
                      setRestore((r) => {
                        const n = { ...r };
                        if (e.target.checked) n[p.ref] = "";
                        else delete n[p.ref];
                        return n;
                      })
                    }
                  />{" "}
                  Restore {p.ref} ({fmt.n(p.qty)} {p.uom}, dock{" "}
                  {fmt.date(p.commit_date)})
                </label>
                {restore[p.ref] !== undefined && (
                  <input
                    style={{
                      width: 420,
                      borderColor: restore[p.ref].trim()
                        ? undefined
                        : "var(--red-line)",
                    }}
                    placeholder="How was it verified? (required)"
                    value={restore[p.ref]}
                    onChange={(e) =>
                      setRestore((r) => ({ ...r, [p.ref]: e.target.value }))
                    }
                    autoFocus
                  />
                )}
              </div>
            ))}
          </div>
        )}
        <label className="small" style={{ display: "block", marginTop: 10 }}>
          <input
            type="checkbox"
            checked={reschedule}
            onChange={(e) => setReschedule(e.target.checked)}
          />{" "}
          Reschedule blocked PO quantity to the first usable post-restart
          receipt
        </label>
        <ErrorBox error={err} />
      </Card>
      {!result && <Skeleton rows={6} />}
      {result && (
        <ScenarioResult
          sc={savedSc ?? result}
          inc={inc}
          onDecided={onSaved}
          footer={
            !savedSc && (
              <div
                className="form-row"
                style={{ marginTop: 14, marginBottom: 0 }}
              >
                <button
                  className="primary"
                  onClick={save}
                  disabled={!canEdit || missingReasons.length > 0 || busy}
                >
                  Save scenario
                </button>
                <span className="muted small">
                  {!canEdit
                    ? "Viewers can explore but not save."
                    : missingReasons.length
                      ? `Add a verification reason for ${missingReasons.join(", ")} to save.`
                      : "Saving freezes these inputs so anyone can reproduce the result, then lets you record a decision."}
                </span>
              </div>
            )
          }
        />
      )}
    </>
  );
}

/* ================================================================ result */

function dayOf(start: string, iso: string | null | undefined) {
  if (!iso) return null;
  return (
    Math.round(
      (new Date(iso + "T00:00:00").getTime() -
        new Date(start + "T00:00:00").getTime()) /
        86400000,
    ) + 1
  );
}

/** Normalise old (single alternate) and new (responses + plan) scenario results. */
function options(r: any) {
  const resps: any[] =
    r.responses ??
    (r.alternate
      ? [
          {
            key: "r0",
            type: "alternate",
            label: r.alternate.site_code,
            ...r.alternate,
          },
        ]
      : []);
  const list = resps.map((x, i) => ({
    ...x,
    color: RESP_COLORS[i % RESP_COLORS.length],
    title: `Outage + ${x.label ?? x.site_code}`,
  }));
  if (r.plan)
    list.push({ ...r.plan, color: PLAN_COLOR, title: "Combined plan" });
  return list;
}

function ScenarioResult({
  sc,
  inc,
  onDecided,
  footer,
}: {
  sc: any;
  inc: any;
  onDecided: () => void;
  footer?: React.ReactNode;
}) {
  const { user } = useUser();
  const toast = useToast();
  const r = sc.results;
  const opts = useMemo(() => options(r), [sc]);
  const ok = opts.filter((x) => !x.error);
  const costs = r.costs;
  const bestKey: string | null = costs
    ? costs.best
    : ok.length && ok[0].ending_backlog < r.outage.ending_backlog
      ? ok[0].key
      : null;
  const best = ok.find((x) => x.key === bestKey) ?? null;
  const [tab, setTab] = useState<string>("outage");
  const [deciding, setDeciding] = useState(false);
  useEffect(() => setTab(best ? best.key : "outage"), [sc]);
  const uom = sc.inputs.part.uom;
  const H = sc.inputs.horizon_days;
  const start = sc.inputs.start_date;
  const rate = costs?.rate_per_unit_day ?? null;

  const series = useMemo(() => {
    const s = [
      { label: "Normal supply", color: COLORS.normal, rows: r.normal.rows },
      { label: "Outage", color: COLORS.outage, rows: r.outage.rows },
    ];
    const shown = r.plan
      ? ok.filter((x) => x.key === "plan" || x.key === bestKey)
      : ok.slice(0, 4);
    shown.forEach((x) =>
      s.push({ label: x.title, color: x.color, rows: x.rows }),
    );
    return s;
  }, [sc]);

  // outage sites: new scenarios carry a list, old ones a single outage
  const sitesOut: any[] = r.outages ?? [
    (() => {
      const o = sc.inputs.outage;
      let fu = null;
      if (o?.expected_restart) {
        const d = new Date(o.expected_restart + "T00:00:00");
        d.setDate(
          d.getDate() + o.production_days + o.transit_days + o.inspection_days,
        );
        fu = d.toISOString().slice(0, 10);
      }
      return {
        site_code: inc.site_code,
        expected_restart: o?.expected_restart,
        first_usable_receipt: fu,
        capacity_pct: 0,
      };
    })(),
  ];
  const markers: Marker[] = [];
  const multi = sitesOut.length > 1;
  sitesOut.forEach((o) => {
    const rd = dayOf(start, o.expected_restart);
    if (rd)
      markers.push({
        day: rd,
        label: multi ? `${o.site_code} restart` : "site restart",
        color: "var(--amber)",
      });
    const fu = dayOf(start, o.first_usable_receipt);
    if (fu)
      markers.push({
        day: fu,
        label: multi ? `${o.site_code} first receipt` : "first usable receipt",
        color: "var(--green)",
      });
  });
  const arrivals = (r.plan ? r.plan.parts : ok).filter(
    (x: any) => !x.error && x.arrival_day && x.arrival_day <= H,
  );
  arrivals
    .slice(0, 4)
    .forEach((x: any, i: number) =>
      markers.push({
        day: x.arrival_day,
        label: `${x.label} arrives`,
        color: RESP_COLORS[i % RESP_COLORS.length],
      }),
    );

  const shortTxt = (p: any) =>
    p.first_shortage_date
      ? `runs short ${fmt.date(p.first_shortage_date)} (day ${p.first_shortage_day})`
      : "has no shortage";
  const out = r.outage;
  const verdictTone = !out.first_shortage_date
    ? "good"
    : best && best.ending_backlog === 0
      ? "good"
      : best && best.ending_backlog < out.ending_backlog
        ? "mid"
        : "bad";

  const delta = (v: number, base: number) => {
    const d = v - base;
    if (!d) return null;
    return (
      <span className={`delta ${d < 0 ? "good" : "bad"}`}>
        {d < 0 ? "▼" : "▲"} {fmt.n(Math.abs(d))}
      </span>
    );
  };
  const dayDelta = (p: any) => {
    if (!out.first_shortage_day) return null;
    if (!p.first_shortage_day)
      return <span className="delta good">no shortage</span>;
    const d = p.first_shortage_day - out.first_shortage_day;
    return d ? (
      <span className={`delta ${d > 0 ? "good" : "bad"}`}>
        {d > 0 ? `+${d} days later` : `${d} days`}
      </span>
    ) : null;
  };
  const money = (v: number | null | undefined) =>
    v === null || v === undefined ? (
      <Badge value="unknown" tone="amber" />
    ) : (
      fmt.money(v)
    );

  const col = (
    label: string,
    p: any,
    color: string,
    isBest: boolean,
    isResponse: boolean,
    extra?: React.ReactNode,
  ) => (
    <div key={label} className={`col ${isBest ? "best" : ""}`}>
      <h4>
        <span className="swatch" style={{ background: color }} /> {label}{" "}
        {isBest && <Badge value="best option" tone="blue" />}
      </h4>
      <dl>
        <dt>
          First shortage <Help term="firstShortage" />
        </dt>
        <dd>
          {p.first_shortage_date
            ? `${fmt.date(p.first_shortage_date)} (day ${p.first_shortage_day})`
            : "none in horizon"}
          {isResponse && dayDelta(p)}
        </dd>
        <dt>
          Backlog at day {H} <Help term="backlog" />
        </dt>
        <dd>
          {fmt.n(p.ending_backlog)} {uom}
          {isResponse && delta(p.ending_backlog, out.ending_backlog)}
        </dd>
        <dt>Peak backlog</dt>
        <dd>{fmt.n(p.peak_backlog)}</dd>
        {extra}
        {costs && (
          <>
            <dt>
              Cost of being short <Help term="shortageCost" />
            </dt>
            <dd>{money(p.shortage_cost)}</dd>
          </>
        )}
      </dl>
    </div>
  );

  const respExtra = (x: any) =>
    x.key === "plan" ? (
      <>
        <dt>Steps</dt>
        <dd className="plan-steps">
          {x.parts.map((p: any, i: number) => (
            <div key={i}>
              {p.error ? (
                <span className="muted">{p.label}: not counted</span>
              ) : (
                `${p.label}: ${fmt.n(p.usable_qty)} on day ${p.arrival_day}`
              )}
            </div>
          ))}
        </dd>
        <dt>Response cost</dt>
        <dd>{fmt.money(x.response_cost)}</dd>
      </>
    ) : (
      <>
        <dt>Usable (day)</dt>
        <dd>
          {fmt.n(x.usable_qty)}{" "}
          {x.arrival_date
            ? `from ${fmt.date(x.arrival_date)} (day ${x.arrival_day})`
            : ""}
        </dd>
        {x.type === "alternate" && (
          <>
            <dt>Requested → ordered</dt>
            <dd>
              {fmt.n(x.requested_qty)} → {fmt.n(x.ordered_qty ?? x.usable_qty)}
            </dd>
            <dt>
              Free capacity <Help term="pool" />
            </dt>
            <dd>
              {x.capacity_available === null ||
              x.capacity_available === undefined
                ? "unknown"
                : fmt.n(x.capacity_available)}
            </dd>
            <dt>
              Premium <Help term="premium" />
            </dt>
            <dd>
              {fmt.money(
                x.cost_before_freight ?? x.incremental_cost_before_freight,
              )}{" "}
              <span className="muted small">
                ({fmt.n(x.usable_qty)} × {fmt.money(x.premium_per_unit)})
              </span>
            </dd>
          </>
        )}
        {x.type === "transfer" && x.donor_first_shortage_after && (
          <>
            <dt>{x.from_plant_code} after</dt>
            <dd className="bad-text">
              short {fmt.date(x.donor_first_shortage_after)}
            </dd>
          </>
        )}
        {x.type === "expedite" && (
          <>
            <dt>Dock date</dt>
            <dd>
              {fmt.date(x.old_dock_date)} → {fmt.date(x.new_dock_date)}
            </dd>
          </>
        )}
        {(x.freight_cost ?? 0) > 0 && (
          <>
            <dt>Freight</dt>
            <dd>{fmt.money(x.freight_cost)}</dd>
          </>
        )}
        <dt>Response cost</dt>
        <dd>{fmt.money(x.cost_total ?? x.incremental_cost_total)}</dd>
      </>
    );

  const assumptionsOf = (best ?? r.outage).assumptions ?? [];
  const tabs = [
    { key: "normal", label: "Normal supply", p: r.normal },
    { key: "outage", label: "Outage", p: r.outage },
    ...ok.map((x) => ({ key: x.key, label: x.title, p: x })),
  ];
  const tabP = (tabs.find((t) => t.key === tab) ?? tabs[1]).p;
  const notes = ok.filter(
    (x) =>
      x.key !== "plan" &&
      ((x.limited_by ?? []).length || (x.flags ?? []).length),
  );

  return (
    <Card
      title={
        <>
          {sc.id ? `Scenario #${sc.id}` : "Live comparison"} — {sc.part_number}{" "}
          @ {sc.plant_code}, {H} days from {fmt.date(start)}
        </>
      }
      actions={
        sc.id && (
          <>
            <button
              onClick={() =>
                api
                  .post(`/api/scenarios/${sc.id}/reproduce`)
                  .then((x) =>
                    toast(
                      x.identical ? "ok" : "error",
                      x.identical
                        ? "Reproduced from frozen inputs: identical result."
                        : "Re-run differs from the stored result!",
                    ),
                  )
              }
              title="Re-run the engine on the frozen inputs"
            >
              Reproduce
            </button>
            {can(user, "analyst") && (
              <button className="primary" onClick={() => setDeciding(true)}>
                Record decision…
              </button>
            )}
          </>
        )
      }
    >
      <div className={`verdict ${verdictTone}`}>
        {!out.first_shortage_date ? (
          <>
            ✓ Even with the outage, <strong>{sc.plant_code}</strong> has enough{" "}
            {sc.part_number} for the next {H} days.
          </>
        ) : (
          <>
            Without action, <strong>{sc.plant_code}</strong> {shortTxt(out)} and
            is{" "}
            <strong>
              {fmt.n(out.ending_backlog)} {uom}
            </strong>{" "}
            short by day {H}
            {out.shortage_cost != null && (
              <>
                {" "}
                — about <strong>{fmt.money(out.shortage_cost)}</strong> in
                shortage cost
              </>
            )}
            .{" "}
            {best ? (
              <>
                Best option: <strong>{best.title}</strong> — it {shortTxt(best)}
                {best.ending_backlog ? (
                  <>
                    {" "}
                    and <strong>{fmt.n(best.ending_backlog)}</strong> remain
                    short
                  </>
                ) : (
                  <> and the gap is fully covered</>
                )}{" "}
                for{" "}
                <strong>
                  {fmt.money(
                    best.response_cost ??
                      best.cost_total ??
                      best.incremental_cost_total,
                  )}
                </strong>
                {best.total_cost != null && (
                  <> ({fmt.money(best.total_cost)} all-in)</>
                )}
                .
              </>
            ) : ok.length ? (
              <>
                None of the responses beats doing nothing
                {costs?.rate_per_unit_day != null ? " on total cost" : ""}.
              </>
            ) : opts.length ? (
              <>The selected response can't be calculated: {opts[0].error}.</>
            ) : (
              <>
                Pick a backup source or add a response above to see how much of
                the gap it covers.
              </>
            )}
          </>
        )}
      </div>
      {multi && (
        <div className="site-strip">
          {sitesOut.map((o) => (
            <span key={o.site_code} className="site-pill">
              <strong>{o.site_code}</strong>{" "}
              {o.capacity_pct ? `${o.capacity_pct}% shipping` : "down"} ·
              restart{" "}
              {o.expected_restart ? fmt.date(o.expected_restart) : "unknown"} ·
              first receipt{" "}
              {o.first_usable_receipt
                ? fmt.date(o.first_usable_receipt)
                : "unknown"}
            </span>
          ))}
        </div>
      )}
      <div className="stats">
        <div className="stat">
          <div className="stat-label">
            Opening usable <Help term="usable" />
          </div>
          <div className="stat-value">
            {sc.inputs.opening_usable === null
              ? "unknown"
              : fmt.n(sc.inputs.opening_usable)}
          </div>
          <div className="stat-sub">
            {sc.inputs.quarantined
              ? `${fmt.n(sc.inputs.quarantined)} quarantined excluded`
              : "no quarantine"}{" "}
            · as of {fmt.date(sc.inputs.inventory_as_of)}
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">Demand in horizon</div>
          <div className="stat-value">
            {fmt.n(
              Object.values(sc.inputs.demand as Record<string, number>).reduce(
                (a, b) => a + b,
                0,
              ),
            )}
          </div>
          <div className="stat-sub">
            {Object.keys(sc.inputs.demand).length} dated lines
          </div>
        </div>
        <div className="stat red">
          <div className="stat-label">Blocked by outage</div>
          <div className="stat-value">
            {fmt.n(
              r.blocked_receipts.reduce((a: number, b: any) => a + b.qty, 0),
            )}
          </div>
          <div className="stat-sub">
            {fmt.plural(r.blocked_receipts.length, "receipt line")}
            {sitesOut.some((o) => o.capacity_pct) ? " · partial outage" : ""}
          </div>
        </div>
        <div
          className={`stat ${r.confidence.level === "high" ? "green" : r.confidence.level === "medium" ? "amber" : "red"}`}
        >
          <div className="stat-label">
            Confidence <Help term="confidence" />
          </div>
          <div className="stat-value">{r.confidence.level}</div>
          <div className="stat-sub">
            {fmt.plural(r.confidence.reasons.length, "input note")} below
          </div>
        </div>
      </div>
      <div className="compare">
        {col("Normal supply", r.normal, COLORS.normal, false, false)}
        {col(
          "Outage",
          r.outage,
          COLORS.outage,
          bestKey === "outage" || (!best && !costs),
          false,
        )}
        {opts.map((x) =>
          x.error ? (
            <div key={x.key} className="col">
              <h4>
                <span className="swatch" style={{ background: x.color }} />{" "}
                {x.title}
              </h4>
              <div className="error-box">{x.error}</div>
            </div>
          ) : (
            col(x.title, x, x.color, x.key === bestKey, true, respExtra(x))
          ),
        )}
      </div>
      {costs && ok.length > 0 && (
        <div style={{ marginTop: 14 }}>
          <h4 style={{ margin: "0 0 6px" }}>
            Cost comparison{" "}
            <span className="muted small" style={{ fontWeight: 400 }}>
              {rate != null
                ? `${fmt.money(rate)} per unit short per day (${costs.rate_status === "assumed" ? "planner-entered" : "part setting"})`
                : "cost of being short unknown — ranked by shortage instead"}{" "}
              · best = {costs.basis}
            </span>
          </h4>
          <div className="table-wrap">
            <table className="dense cost-table">
              <thead>
                <tr>
                  <th>Option</th>
                  <th className="num">Backlog day {H}</th>
                  <th className="num">
                    Unit-days short{" "}
                    <Help text="Sum of the backlog on every day of the horizon: 100 units short for 3 days = 300 unit-days." />
                  </th>
                  <th className="num">Response cost</th>
                  <th className="num">Cost of being short</th>
                  <th className="num">Total</th>
                </tr>
              </thead>
              <tbody>
                {costs.options.map((o: any) => (
                  <tr
                    key={o.key}
                    className={o.key === costs.best ? "best-row" : ""}
                  >
                    <td>
                      {o.label.replace(/^Outage \+ /, "+ ")}{" "}
                      {o.key === costs.best && (
                        <Badge value="best" tone="blue" />
                      )}
                    </td>
                    <td className="num">{fmt.n(o.ending_backlog)}</td>
                    <td className="num">{fmt.n(o.backlog_unit_days)}</td>
                    <td className="num">{fmt.money(o.response_cost)}</td>
                    <td className="num">{money(o.shortage_cost)}</td>
                    <td className="num">
                      <strong>{money(o.total_cost)}</strong>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {notes.length > 0 && (
        <div className="note" style={{ marginTop: 10 }}>
          {notes.map((x) => (
            <div key={x.key}>
              <strong>{x.label}:</strong>
              {(x.limited_by ?? []).map((l: string) => (
                <div key={l}>
                  <Badge value="limited" tone="amber" /> {l}
                </div>
              ))}
              {(x.flags ?? []).map((l: string) => (
                <div key={l}>
                  <Badge value="review" tone="amber" /> {l}
                </div>
              ))}
              {x.calendar_note && (
                <div>
                  <Badge value="calendar" tone="amber" /> {x.calendar_note}
                </div>
              )}
            </div>
          ))}
          {r.alternate?.capacity_allocations?.length > 0 && (
            <div className="small muted">
              Pool allocations:{" "}
              {r.alternate.capacity_allocations
                .map(
                  (a: any) =>
                    `decision #${a.decision_id} ${fmt.n(a.qty)} (${a.status})`,
                )
                .join("; ")}
            </div>
          )}
        </div>
      )}
      <div style={{ marginTop: 14 }}>
        <ProjectionChart series={series} markers={markers} />
      </div>
      <div className="grid2" style={{ marginTop: 12 }}>
        <div>
          <Confidence c={r.confidence} />
          <details open>
            <summary>
              <strong>Assumptions</strong>
            </summary>
            <ul className="tight small">
              {assumptionsOf.map((a: string, i: number) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </details>
        </div>
        <div>
          <h4 style={{ marginTop: 0 }}>How each receipt was treated</h4>
          <table className="dense small">
            <thead>
              <tr>
                <th>Ref</th>
                <th className="num">Qty</th>
                <th>
                  Usable <Help term="usableDate" />
                </th>
                <th>Treatment</th>
              </tr>
            </thead>
            <tbody>
              {sc.inputs.receipts.map((x: any) => {
                const b = r.blocked_receipts.find((y: any) => y.ref === x.ref);
                const ex = r.normal.receipts_excluded.find(
                  (y: any) => y.ref === x.ref,
                );
                const restored = (sc.request.restored_receipts ?? []).find(
                  (y: any) => y.ref === x.ref,
                );
                return (
                  <tr key={x.ref}>
                    <td>
                      {x.ref}{" "}
                      {x.in_transit && <Badge value="in transit" tone="blue" />}
                    </td>
                    <td className="num">{fmt.n(x.qty)}</td>
                    <td>{fmt.date(x.usable_date)}</td>
                    <td>
                      {b ? (
                        <Badge value={b.reason} tone="red" />
                      ) : restored ? (
                        <Badge
                          value={`restored: ${restored.reason}`}
                          tone="green"
                        />
                      ) : ex ? (
                        ex.reason
                      ) : (
                        <span className="muted">{x.note}</span>
                      )}
                    </td>
                  </tr>
                );
              })}
              {sc.inputs.receipts_excluded_at_load.map((x: any) => (
                <tr key={x.ref}>
                  <td>{x.ref}</td>
                  <td className="num">{fmt.n(x.qty)}</td>
                  <td>—</td>
                  <td>
                    <Badge value="excluded" tone="amber" /> {x.reason}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <details style={{ marginTop: 12 }}>
        <summary>
          <strong>Day-by-day table</strong>
        </summary>
        <div className="tabs" style={{ marginTop: 8 }}>
          {tabs.map((t) => (
            <button
              key={t.key}
              className={tab === t.key ? "active" : ""}
              onClick={() => setTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>
        <DayTable rows={tabP.rows} firstShortageDay={tabP.first_shortage_day} />
      </details>
      {footer}
      {deciding && (
        <DecisionModal
          sc={sc}
          inc={inc}
          opts={opts}
          bestKey={bestKey}
          onClose={() => setDeciding(false)}
          onSaved={() => {
            setDeciding(false);
            onDecided();
          }}
        />
      )}
    </Card>
  );
}

function DecisionModal({ sc, inc, opts, bestKey, onClose, onSaved }: any) {
  const { meta, user } = useUser();
  const toast = useToast();
  const out = sc.results.outage;
  // what can be recorded: each response on its own, the whole plan (one decision per step), or a manual option
  const choices: {
    value: string;
    label: string;
    key?: string;
    type?: string;
    info?: any;
  }[] = [];
  opts
    .filter((x: any) => !x.error && x.key !== "plan")
    .forEach((x: any) =>
      choices.push({
        value: x.key,
        key: x.key,
        type: x.type,
        label: `${RESP_TYPE_LABEL[x.type]}: ${x.label}`,
        info: x,
      }),
    );
  const plan = opts.find((x: any) => x.key === "plan" && !x.error);
  if (plan)
    choices.unshift({
      value: "plan",
      label: `Combined plan — ${plan.parts.filter((p: any) => !p.error).length} steps, one decision each`,
      info: plan,
    });
  choices.push(
    {
      value: "accept_shortage",
      label: "Accept shortage / reschedule production",
    },
    { value: "other", label: "Other (describe below)" },
  );
  const initial = choices.find((c) => c.value === bestKey) ?? choices[0];
  const text = (c: any) => {
    const p = c.info;
    if (!p) return "";
    return `${c.value === "plan" ? "Run the combined plan" : `Use ${p.label}`}: moves first shortage from day ${out.first_shortage_day ?? "none"} to ${p.first_shortage_day ?? "none"} and cuts backlog from ${out.ending_backlog} to ${p.ending_backlog} for ${fmt.money(p.response_cost ?? p.cost_total)}${p.total_cost != null ? ` (${fmt.money(p.total_cost)} incl. cost of being short vs ${fmt.money(out.total_cost)} doing nothing)` : ""}.`;
  };
  const [choice, setChoice] = useState(initial.value);
  const [f, setF] = useState<any>({
    rationale: text(initial),
    owner: user?.username,
    due_date: meta.today,
  });
  const [edited, setEdited] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const cur = choices.find((c) => c.value === choice)!;
  const pick = (v: string) => {
    setChoice(v);
    if (!edited)
      setF((x: any) => ({
        ...x,
        rationale: text(choices.find((c) => c.value === v)),
      }));
  };
  const save = async () => {
    setErr(null);
    const base = {
      ...f,
      incident_id: inc.id,
      scenario_id: sc.id,
      part_id: sc.part_id,
      plant_id: sc.plant_id,
    };
    try {
      if (choice === "plan") {
        const steps = plan.parts
          .map((p: any, i: number) => ({ p, i }))
          .filter(({ p }: any) => !p.error);
        const made = [];
        for (const { p, i } of steps)
          made.push(
            await api.post("/api/decisions", {
              ...base,
              option: OPTION_FOR[p.type],
              response_key: `plan:${i}`,
              rationale: `${f.rationale}\nStep: ${p.label}`,
            }),
          );
        toast(
          "ok",
          `${made.length} decisions proposed (#${made.map((d: any) => d.id).join(", #")}). An approver must approve them.`,
        );
      } else {
        const d = await api.post("/api/decisions", {
          ...base,
          option: cur.key ? OPTION_FOR[cur.type!] : choice,
          response_key: cur.key ?? null,
        });
        toast(
          "ok",
          `Decision #${d.id} proposed — ${fmt.n(d.allocated_qty)} units, ${fmt.money(d.estimated_cost)}. An approver must approve it.`,
        );
      }
      onSaved();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <Modal
      title={`Record a decision from scenario #${sc.id}`}
      width={660}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button
            className="primary"
            onClick={save}
            disabled={f.rationale.trim().length < 5}
          >
            {choice === "plan" ? "Propose all steps" : "Propose decision"}
          </button>
        </>
      }
    >
      <p className="muted small" style={{ marginTop: 0 }}>
        This records the decision and links its frozen scenario. No PO or
        supplier message is sent.
      </p>
      <Field label="What was decided">
        <div className="choice-list" role="radiogroup">
          {choices.map((c) => (
            <label
              key={c.value}
              className={`choice ${choice === c.value ? "on" : ""}`}
            >
              <input
                type="radio"
                name="decision-choice"
                checked={choice === c.value}
                onChange={() => pick(c.value)}
              />{" "}
              {c.label}
              {c.value === bestKey && <Badge value="best option" tone="blue" />}
              {c.info && (
                <span className="muted small">
                  {" "}
                  · backlog {fmt.n(c.info.ending_backlog)} ·{" "}
                  {fmt.money(c.info.response_cost ?? c.info.cost_total)}
                </span>
              )}
            </label>
          ))}
        </div>
      </Field>
      <div className="form-row" style={{ marginTop: 10 }}>
        <Field label="Owner">
          <select
            value={f.owner}
            onChange={(e) => setF({ ...f, owner: e.target.value })}
            aria-label="Owner"
          >
            {meta.users.map((u: any) => (
              <option key={u.username} value={u.username}>
                {u.display_name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Due date">
          <input
            type="date"
            value={f.due_date}
            onChange={(e) => setF({ ...f, due_date: e.target.value })}
            aria-label="Due date"
          />
        </Field>
      </div>
      <Field label="Rationale *">
        <textarea
          value={f.rationale}
          onChange={(e) => {
            setEdited(true);
            setF({ ...f, rationale: e.target.value });
          }}
          aria-label="Rationale"
          style={{ minHeight: 100 }}
        />
      </Field>
      <ErrorBox error={err} />
    </Modal>
  );
}

/* ================================================================ decisions table (shared) */

export function DecisionTable({
  rows,
  onChange,
}: {
  rows: any[];
  onChange: () => void;
}) {
  const { sorted, th } = useSort(rows, { key: "id", dir: -1 });
  if (!rows.length)
    return (
      <p className="muted">
        No decisions yet. Save a scenario, then use “Record decision…”.
      </p>
    );
  return (
    <table>
      <thead>
        <tr>
          {th("id", "#")}
          {th("part_number", "Part / plant")}
          {th("option", "Response")}
          {th("allocated_qty", "Qty", "num")}
          {th("estimated_cost", "Est. cost", "num")}
          {th("due_date", "Owner / due")}
          {th("status", "Status")}
          <th>Rationale &amp; trail</th>
          <th>Next step</th>
        </tr>
      </thead>
      <tbody>
        {sorted.map((d: any) => (
          <tr key={d.id}>
            <td>#{d.id}</td>
            <td>
              {d.part_number} @ {d.plant_code}
              {d.incident_id && (
                <div className="small">
                  <Link to={`/incidents/${d.incident_id}`}>
                    incident #{d.incident_id}
                  </Link>
                  {d.scenario_id && (
                    <span className="muted"> · scenario #{d.scenario_id}</span>
                  )}
                </div>
              )}
            </td>
            <td>
              {d.option.replace("_", " ")}{" "}
              {d.site_code ? <span className="muted">({d.site_code})</span> : d.details?.label && <span className="muted">({d.details.label})</span>}
            </td>
            <td className="num">{fmt.n(d.allocated_qty)}</td>
            <td className="num">{fmt.money(d.estimated_cost)}</td>
            <td>
              {d.owner}
              <div className={`small ${d.overdue ? "" : "muted"}`}>
                due {fmt.date(d.due_date)}{" "}
                {d.overdue && <Badge value="overdue" tone="red" />}
              </div>
            </td>
            <td>
              <Badge value={d.status} />
            </td>
            <td className="small" style={{ maxWidth: 360 }}>
              {d.rationale}
              <div>
                <DiscussLink to={`/approvals?decision=${d.id}`} n={d.comment_count ?? 0} />
              </div>
              <div className="muted">
                proposed by {d.proposed_by}
                {d.approved_by && ` · approved by ${d.approved_by}`}
                {d.completion_note && ` · done: ${d.completion_note}`}
                {d.verified_by &&
                  ` · closure verified by ${d.verified_by}: ${d.verification_note}`}
                {d.status === "rejected" &&
                  ` · rejected: ${d.verification_note}`}
              </div>
            </td>
            <td>
              <DecisionActions d={d} onChange={onChange} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
