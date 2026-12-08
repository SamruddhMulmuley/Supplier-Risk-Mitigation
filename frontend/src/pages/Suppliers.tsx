import React, { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, Field, useLoad } from "../components";
import { can, useUser } from "../ctx";
import { Help, Skeleton, useSort, useToast } from "../ui";
import type { SupplierRow } from "../types";
import { Tier2Card } from "./Chain";
import { SupplierQualityCard } from "./Quality";
import { FinancialCard } from "./Signals";
import { SupplierPortalCard } from "./SupplierWork";
import { ActionsTable, NewActionModal } from "./Actions";
import { AssessmentView, ReviewBadge } from "./Assessments";

const COMPLIANCE_TONE: Record<string, "green" | "amber" | "red" | "gray"> = {
  clear: "green",
  review: "amber",
  blocked: "red",
  overdue: "amber",
  not_screened: "gray",
};

/** Trade-compliance screening (denied-party lists, forced-labour laws, conflict minerals). */
export function ComplianceBadge({ c }: { c: any }) {
  if (!c) return null;
  const title = [c.screened_on && `Screened ${fmt.date(c.screened_on)}`, c.rescreen_due && `re-screen by ${fmt.date(c.rescreen_due)}`, c.notes]
    .filter(Boolean)
    .join(" · ");
  return <Badge value={c.label} tone={COMPLIANCE_TONE[c.state] ?? "gray"} title={title || undefined} />;
}

export default function Suppliers() {
  const { data, error } = useLoad<SupplierRow[]>("/api/suppliers");
  const nav = useNavigate();
  const risk: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };
  const reviewRank: Record<string, number> = { overdue: 0, never: 1, due_soon: 2, ok: 3 };
  const { sorted, th } = useSort(data ?? [], { key: "assessed_risk" }, {
    assessed_risk: (r: any) => risk[r.assessed_risk] ?? 9,
    next_review_due: (r: any) => `${reviewRank[r.review_status]}${r.next_review_due ?? ""}`,
  });
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Suppliers</h1>
          <p>OTD and DPM are for the last 90 days, inside each supplier's tolerance window. Definitions and denominators are on each profile.</p>
        </div>
      </div>
      <ErrorBox error={error} />
      <Card>
        <table>
          <thead>
            <tr>
              {th("name", "Supplier")}
              <th>Sites</th>
              {th("status", "Status")}
              {th("approved_sources", "Approved sources", "num")}
              {th("critical_parts", "Crit. A parts", "num")}
              {th("assessed_risk", "Assessed risk")}
              <th>Compliance</th>
              <th>Evidence confidence</th>
              {th(
                "next_review_due",
                <>
                  Next review <Help term="review" />
                </>,
              )}
              {th(
                "otd_pct",
                <>
                  OTD 90d <Help term="otd" />
                </>,
                "num",
              )}
              {th(
                "otd_request_pct",
                <>
                  vs request <Help term="otdRequest" />
                </>,
                "num",
              )}
              {th(
                "dpm",
                <>
                  DPM 90d <Help term="dpm" />
                </>,
                "num",
              )}
              {th("open_actions", "Open actions", "num")}
            </tr>
          </thead>
          <tbody>
            {!data && (
              <tr>
                <td colSpan={13}>
                  <Skeleton />
                </td>
              </tr>
            )}
            {sorted.map((s: any) => (
              <tr key={s.id} className="clickable" onClick={() => nav(`/suppliers/${s.id}`)}>
                <td>
                  <Link to={`/suppliers/${s.id}`}>{s.name}</Link> <span className="muted small">{s.code}</span>
                </td>
                <td>{s.sites.join(", ")}</td>
                <td>
                  <Badge value={s.status} />
                </td>
                <td className="num">{s.approved_sources}</td>
                <td className="num">{s.critical_parts}</td>
                <td>
                  {s.assessed_risk ? <Badge value={s.assessed_risk} /> : <span className="muted">not assessed</span>}{" "}
                  {s.overridden && <Badge value="overridden" tone="amber" title={`Suggested ${s.suggested_risk}`} />}
                </td>
                <td>
                  <ComplianceBadge c={s.compliance} />
                </td>
                <td>{s.evidence_confidence ? <Badge value={s.evidence_confidence} tone="gray" /> : "—"}</td>
                <td>
                  <ReviewBadge status={s.review_status} due={s.next_review_due} days={s.days_to_review} />
                </td>
                <td className="num">{s.otd_pct === null || s.otd_pct === undefined ? "no data" : `${s.otd_pct}%`}</td>
                <td className="num">{s.otd_request_pct === null || s.otd_request_pct === undefined ? "no data" : `${s.otd_request_pct}%`}</td>
                <td className="num">{s.dpm === null || s.dpm === undefined ? "no data" : fmt.n(s.dpm)}</td>
                <td className="num">{s.open_actions}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </>
  );
}

export function SupplierProfile() {
  const { id } = useParams();
  const [window_, setWindow] = useState(90);
  const { data: s, error, reload } = useLoad<any>(`/api/suppliers/${id}?window_days=${window_}`, [window_]);
  const { user, meta, refresh } = useUser();
  const [addingAction, setAddingAction] = useState(false);
  const [showDone, setShowDone] = useState(false);
  if (error) return <ErrorBox error={error} />;
  if (!s) return <Skeleton rows={10} />;
  const m = s.metrics;
  const rv = s.review;
  const openActs = s.actions.filter((a: any) => a.status === "open");
  const changed = () => {
    reload();
    refresh();
  };
  return (
    <>
      <div className="page-head">
        <div>
          <div className="muted small">
            <Link to="/suppliers">Suppliers</Link> / {s.code}
          </div>
          <h1>
            {s.name} <Badge value={s.status} /> <ComplianceBadge c={s.compliance} />
          </h1>
          <p>
            {s.country} · owner {s.owner} · {fmt.plural(s.sites.length, "site")}
          </p>
        </div>
        <label className="small">
          Metric window{" "}
          <select value={window_} onChange={(e) => setWindow(Number(e.target.value))}>
            {[30, 90, 180].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </select>
        </label>
      </div>
      {s.compliance && s.compliance.state !== "clear" && (
        <div className={`review-banner ${s.compliance.state === "blocked" ? "overdue" : "due_soon"}`}>
          <ComplianceBadge c={s.compliance} />
          <span>
            {s.compliance.state === "blocked"
              ? "Do not place new orders: this supplier is blocked by trade-compliance screening, and it does not count as a backup."
              : s.compliance.state === "review"
                ? "Trade-compliance screening has an open question. Resolve it before relying on this supplier."
                : s.compliance.state === "overdue"
                  ? `Trade-compliance screening is out of date (last ${fmt.date(s.compliance.screened_on)}); screen at least yearly.`
                  : "This supplier has not been screened against denied-party and forced-labour lists."}
            {s.compliance.notes && <span className="muted"> {s.compliance.notes}.</span>}
          </span>
        </div>
      )}
      {rv.review_status !== "ok" && (
        <div className={`review-banner ${rv.review_status}`}>
          <ReviewBadge status={rv.review_status} due={rv.next_review_due} days={rv.days_to_review} />
          <span>
            {rv.review_status === "never"
              ? "This supplier has never been risk-assessed."
              : rv.review_status === "overdue"
                ? `The reassessment was due ${fmt.date(rv.next_review_due)}.`
                : `Reassessment due ${fmt.date(rv.next_review_due)}.`}{" "}
            Reassess at least every {s.assessments[0] ? s.review_policy_days[s.assessments[0].assessed_risk] : "—"} days at its current risk.
          </span>
          {can(user, "analyst") && <Link to="/assessments">New assessment →</Link>}
        </div>
      )}
      {m && <Metrics m={m} title="All sites" tolerance={<Tolerance s={s} canEdit={can(user, "analyst")} onSaved={reload} />} />}

      {s.sites.map((site: any) => (
        <Card
          key={site.id}
          title={
            <>
              Site {site.code} — {site.name} <span className="muted">({site.city}, {site.country})</span> <Badge value={site.status} />
            </>
          }
        >
          <div className="grid2">
            <div>
              <h4>Approved parts</h4>
              <table className="dense">
                <thead>
                  <tr>
                    <th>Part</th>
                    <th>Plant</th>
                    <th>Role</th>
                    <th>Status</th>
                    <th>Rev</th>
                    <th>Data</th>
                  </tr>
                </thead>
                <tbody>
                  {site.approved_parts.map((p: any) => (
                    <tr key={p.source_id}>
                      <td>
                        <Link to={`/parts/${p.part_id}?plant=${p.plant_id}`}>{p.part_number}</Link> <Badge value={p.criticality} />
                      </td>
                      <td>{p.plant_code}</td>
                      <td>{p.role}</td>
                      <td>
                        <Badge value={p.approval_status} />
                      </td>
                      <td>{p.approved_revision ?? <Badge value="unknown" />}</td>
                      <td>{p.incomplete.length ? <Badge value={`missing ${p.incomplete.length}`} tone="amber" title={p.incomplete.join(", ")} /> : <Badge value="complete" tone="green" />}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div>
              <h4>Qualification evidence</h4>
              <table className="dense">
                <thead>
                  <tr>
                    <th>Type</th>
                    <th>Reference</th>
                    <th>Part / rev</th>
                    <th>Expires</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {site.evidence.length === 0 && (
                    <tr>
                      <td colSpan={5} className="muted">
                        No evidence on file
                      </td>
                    </tr>
                  )}
                  {site.evidence.map((e: any) => (
                    <tr key={e.id}>
                      <td>{e.evidence_type}</td>
                      <td>{e.reference}</td>
                      <td>
                        {e.part_number ?? "site"} {e.revision && `rev ${e.revision}`}
                      </td>
                      <td>
                        {e.expiry_date ? fmt.date(e.expiry_date) : "—"}
                        {e.days_to_expiry !== null && e.days_to_expiry <= 45 && (
                          <Badge value={e.days_to_expiry < 0 ? "expired" : `${e.days_to_expiry} d`} tone={e.days_to_expiry < 0 ? "red" : "amber"} />
                        )}
                      </td>
                      <td>
                        <Badge value={e.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          <Metrics m={site.metrics} title={`${site.code} trend`} compact />
        </Card>
      ))}

      <div className="grid2">
        <Card
          title={`Actions (${openActs.length} open)`}
          actions={
            <>
              <label className="small">
                <input type="checkbox" checked={showDone} onChange={(e) => setShowDone(e.target.checked)} /> show done
              </label>{" "}
              {can(user, "analyst") && (
                <button className="small-btn" onClick={() => setAddingAction(true)}>
                  + Add
                </button>
              )}
            </>
          }
        >
          <ActionsTable items={showDone ? s.actions : openActs} onChanged={changed} showSupplier={false} />
        </Card>
        <StatusDecisions s={s} canDecide={can(user, "approver")} onSaved={reload} today={meta.today} />
      </div>

      {addingAction && (
        <NewActionModal
          supplier={{ id: s.id, name: s.name }}
          onClose={() => setAddingAction(false)}
          onDone={() => {
            setAddingAction(false);
            changed();
          }}
        />
      )}

      <h2>Quality</h2>
      <SupplierQualityCard
        cars={s.corrective_actions ?? []}
        containments={s.containments ?? []}
        siteId={s.sites?.length === 1 ? s.sites[0].id : undefined}
      />

      <FinancialCard f={s.financial} />

      <h2>Working with {s.name}</h2>
      <SupplierPortalCard supplierId={s.id} supplierName={s.name} />

      <h2>Supply base</h2>
      <Tier2Card rows={s.tier2 ?? []} />

      <h2>Assessments</h2>
      {s.assessments.length === 0 && <p className="muted">No assessments.</p>}
      {s.assessments.map((a: any) => (
        <AssessmentView key={a.id} a={a} />
      ))}

      <h2>History of material changes</h2>
      <Card>
        {s.history.length === 0 && <p className="muted">No recorded changes yet.</p>}
        <table className="dense">
          <tbody>
            {s.history.map((h: any) => (
              <tr key={h.id}>
                <td style={{ whiteSpace: "nowrap" }}>{fmt.dt(h.at)}</td>
                <td>{h.username}</td>
                <td>
                  {h.entity} {h.action}
                </td>
                <td className="small">
                  <code>{JSON.stringify(h.details)}</code>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </>
  );
}

function tolText(t: any) {
  const early = t.early_days === null || t.early_days === undefined ? "any days early" : t.early_days === 0 ? "not early" : `up to ${t.early_days} d early`;
  const late = t.late_days ? `up to ${t.late_days} d late` : "not late";
  return `${early}, ${late}`;
}

function Metrics({ m, title, compact, tolerance }: { m: any; title: string; compact?: boolean; tolerance?: React.ReactNode }) {
  const c = m.current;
  const misses = (early: number, late: number) => [late ? `${late} late` : "", early ? `${early} too early` : ""].filter(Boolean).join(", ");
  return (
    <Card title={`${title}: delivery & quality (${m.window_days}-day window ${fmt.date(m.window_start)} – ${fmt.date(m.window_end)})`}>
      {tolerance}
      <div className="stats">
        <div className="stat">
          <div className="stat-label">
            On time vs commitment <Help term="otd" />
          </div>
          <div className="stat-value">{c.otd_pct === null ? "no data" : `${c.otd_pct}%`}</div>
          <div className="stat-sub">
            {c.otd_numerator} of {c.otd_denominator} receipt lines
            {misses(c.otd_early, c.otd_late) && ` · ${misses(c.otd_early, c.otd_late)}`}
            {c.otd_excluded_no_commit ? ` (${c.otd_excluded_no_commit} excluded: no commit date)` : ""}
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">
            On time vs request <Help term="otdRequest" />
          </div>
          <div className="stat-value">{c.otd_request_pct === null ? "no data" : `${c.otd_request_pct}%`}</div>
          <div className="stat-sub">
            {c.otd_request_numerator} of {c.otd_request_denominator} lines
            {misses(c.otd_request_early, c.otd_request_late) && ` · ${misses(c.otd_request_early, c.otd_request_late)}`}
            {c.otd_request_excluded ? ` (${c.otd_request_excluded} excluded: no requested date)` : ""}
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">
            Defects per million <Help term="dpm" />
          </div>
          <div className="stat-value">{c.dpm === null ? "no data" : fmt.n(c.dpm)}</div>
          <div className="stat-sub">
            {fmt.n(c.defective_units)} defective / {fmt.n(c.inspected_units)} inspected units
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">Avg lead time</div>
          <div className="stat-value">{c.lead_time_days === null ? "no data" : `${c.lead_time_days} d`}</div>
          <div className="stat-sub">{c.lead_time_lines} lines with order date</div>
        </div>
      </div>
      <table className="dense small">
        <thead>
          <tr>
            <th>Month</th>
            {m.trend.map((t: any) => (
              <th key={t.month} className="num">
                {t.month}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>OTD vs request %</td>
            {m.trend.map((t: any) => (
              <td key={t.month} className="num">
                {t.otd_request_pct === null ? "—" : `${t.otd_request_pct}%`}
              </td>
            ))}
          </tr>
          <tr>
            <td>OTD vs commitment % (n)</td>
            {m.trend.map((t: any) => (
              <td key={t.month} className="num">
                {t.otd_pct === null ? "—" : `${t.otd_pct}%`} <span className="muted">({t.otd_denominator})</span>
              </td>
            ))}
          </tr>
          <tr>
            <td>DPM (inspected)</td>
            {m.trend.map((t: any) => (
              <td key={t.month} className="num">
                {t.dpm === null ? "—" : fmt.n(t.dpm)} <span className="muted">({fmt.n(t.inspected_units)})</span>
              </td>
            ))}
          </tr>
          <tr>
            <td>Lead time d</td>
            {m.trend.map((t: any) => (
              <td key={t.month} className="num">
                {t.lead_time_days ?? "—"}
              </td>
            ))}
          </tr>
        </tbody>
      </table>
      {!compact && (
        <details className="small" style={{ marginTop: 8 }}>
          <summary>Metric definitions</summary>
          <ul className="tight">
            {Object.entries(m.definitions).map(([k, v]) => (
              <li key={k}>{String(v)}</li>
            ))}
          </ul>
        </details>
      )}
    </Card>
  );
}

function Tolerance({ s, canEdit, onSaved }: { s: any; canEdit: boolean; onSaved: () => void }) {
  const toast = useToast();
  const [edit, setEdit] = useState(false);
  const [early, setEarly] = useState<string>(s.otd_early_days === null ? "" : String(s.otd_early_days));
  const [late, setLate] = useState<string>(String(s.otd_late_days ?? 0));
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    setErr(null);
    try {
      const r = await api.patch(`/api/suppliers/${s.id}`, { otd_early_days: early === "" ? null : Number(early), otd_late_days: Number(late || 0) });
      toast("ok", r.changed.length ? "Tolerance window saved; OTD recalculated." : "No change.");
      setEdit(false);
      onSaved();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <div className="note" style={{ marginBottom: 10 }}>
      {!edit ? (
        <>
          <strong>On-time tolerance window</strong> <Help term="tolerance" />: a delivery counts as on time if it arrives {tolText({ early_days: s.otd_early_days, late_days: s.otd_late_days })}{" "}
          relative to the date.{" "}
          {canEdit && (
            <button className="link-btn" onClick={() => setEdit(true)}>
              Change
            </button>
          )}
        </>
      ) : (
        <div className="tol-form">
          <Field label="Days early allowed">
            <input type="number" min={0} max={30} value={early} placeholder="any" onChange={(e) => setEarly(e.target.value)} />
          </Field>
          <Field label="Days late allowed">
            <input type="number" min={0} max={30} value={late} onChange={(e) => setLate(e.target.value)} />
          </Field>
          <button className="primary" onClick={save}>
            Save
          </button>
          <button onClick={() => setEdit(false)}>Cancel</button>
          <ErrorBox error={err} />
        </div>
      )}
    </div>
  );
}

function StatusDecisions({ s, canDecide, onSaved, today }: any) {
  const toast = useToast();
  const [f, setF] = useState<any>({ decision: "restricted", site_id: "", scope: "", effective_from: today, effective_to: "", rationale: "" });
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    setErr(null);
    try {
      await api.post(`/api/suppliers/${s.id}/status-decisions`, {
        ...f,
        site_id: f.site_id ? Number(f.site_id) : null,
        effective_to: f.effective_to || null,
      });
      toast("ok", `Recorded: ${s.name} ${f.decision}.`);
      setF({ ...f, rationale: "", scope: "" });
      onSaved();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <Card title="Approval / restriction / hold decisions">
      <table className="dense small">
        <tbody>
          {s.status_decisions.map((d: any) => (
            <tr key={d.id}>
              <td>
                <Badge value={d.decision} />
              </td>
              <td>
                {d.site_code ?? "all sites"}
                {d.part_number && ` · ${d.part_number}`}
                {d.scope && <div className="muted">{d.scope}</div>}
              </td>
              <td>
                {fmt.date(d.effective_from)} – {d.effective_to ? fmt.date(d.effective_to) : "open"}
              </td>
              <td>
                {d.rationale}
                <div className="muted">by {d.decided_by}</div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {canDecide ? (
        <div style={{ marginTop: 10 }}>
          <div className="form-row">
            <Field label="Decision">
              <select value={f.decision} onChange={(e) => setF({ ...f, decision: e.target.value })}>
                <option>approved</option>
                <option>restricted</option>
                <option>hold</option>
              </select>
            </Field>
            <Field label="Site">
              <select value={f.site_id} onChange={(e) => setF({ ...f, site_id: e.target.value })}>
                <option value="">All sites</option>
                {s.sites.map((x: any) => (
                  <option key={x.id} value={x.id}>
                    {x.code}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="From">
              <input type="date" value={f.effective_from} onChange={(e) => setF({ ...f, effective_from: e.target.value })} />
            </Field>
            <Field label="To">
              <input type="date" value={f.effective_to} onChange={(e) => setF({ ...f, effective_to: e.target.value })} />
            </Field>
          </div>
          <Field label="Scope">
            <input value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value })} />
          </Field>
          <Field label="Rationale">
            <textarea value={f.rationale} onChange={(e) => setF({ ...f, rationale: e.target.value })} />
          </Field>
          <ErrorBox error={err} />
          <button className="primary" style={{ marginTop: 6 }} onClick={save} disabled={f.rationale.length < 5}>
            Record decision
          </button>
        </div>
      ) : (
        <p className="muted small">Only approvers can record approval, restriction or hold decisions.</p>
      )}
    </Card>
  );
}
