import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, Field, useLoad } from "../components";
import { can, useUser } from "../ctx";
import { Help, useDebounced, useToast } from "../ui";
import type { SupplierRow } from "../types";

const DIM_LABEL: Record<string, string> = {
  operational: "Operational performance",
  quality: "Quality",
  concentration: "Supply concentration",
  financial: "Financial health",
  compliance: "Compliance",
  cybersecurity: "Cybersecurity",
  continuity: "Business continuity",
};
const RISKS = ["low", "medium", "high", "critical"];

const addDays = (iso: string, n: number) => {
  const d = new Date(iso + "T00:00:00");
  d.setDate(d.getDate() + n);
  return d.toISOString().slice(0, 10);
};

/** Next-review state of a supplier: overdue, due soon, fine, or never assessed. */
export function ReviewBadge({ status, due, days }: { status: string; due?: string | null; days?: number | null }) {
  if (status === "never") return <Badge value="never assessed" tone="gray" />;
  if (status === "overdue") return <Badge value={`overdue ${-(days ?? 0)} d`} tone="red" title={`Was due ${due}`} />;
  if (status === "due_soon") return <Badge value={`due in ${days} d`} tone="amber" title={`Due ${due}`} />;
  return <span className="small">{fmt.date(due)}</span>;
}

export function AssessmentView({ a }: { a: any }) {
  return (
    <Card
      title={
        <>
          {a.supplier_name} {a.site_code && <span className="muted">· {a.site_code}</span>} — {fmt.date(a.assessed_on)}
        </>
      }
      actions={
        <>
          {a.suggested_risk && (
            <>
              Suggested <Badge value={a.suggested_risk} tone="gray" /> →{" "}
            </>
          )}
          Final risk <Badge value={a.assessed_risk} />
          {a.overridden && <Badge value="overridden" tone="amber" title={a.override_reason} />} · Evidence confidence <Badge value={a.evidence_confidence} tone="gray" />
        </>
      }
    >
      {a.overridden && (
        <p className="note" style={{ marginTop: 0 }}>
          <strong>Why the final risk differs from the suggestion ({a.suggested_risk}, score {a.risk_score}):</strong> {a.override_reason}
        </p>
      )}
      <table className="dense">
        <thead>
          <tr>
            <th>Dimension</th>
            <th>Risk score (1 low – 5 high)</th>
            <th>Evidence confidence</th>
            <th>Evidence</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(a.dimensions).map(([k, v]: any) => (
            <tr key={k}>
              <td>{DIM_LABEL[k] ?? k}</td>
              <td>
                <Badge value={v.score} tone={v.score >= 4 ? "red" : v.score === 3 ? "amber" : "green"} />
              </td>
              <td>
                <Badge value={v.confidence} tone="gray" />
              </td>
              <td className="small">{v.evidence}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {a.summary && <p className="small">{a.summary}</p>}
      <p className="muted small">
        Assessor {a.assessor}. {a.risk_score !== null && a.risk_score !== undefined ? `Weighted score ${a.risk_score}. ` : "Recorded before scoring rules existed. "}
        Next review due {fmt.date(a.next_review_due)}
        {a.review_date_set ? "" : " (policy date)"}. Part criticality is a property of the part, not of this assessment.
      </p>
    </Card>
  );
}

export default function Assessments() {
  const { data, error, reload } = useLoad<any>("/api/assessments");
  const suppliers = useLoad<SupplierRow[]>("/api/suppliers").data;
  const { user, meta } = useUser();
  const [show, setShow] = useState(false);
  // the newest assessment per supplier carries its review date; older ones are superseded
  const latest = useMemo(() => {
    const seen = new Set<number>();
    const ids = new Set<number>();
    for (const a of data?.items ?? []) {
      if (!seen.has(a.supplier_id)) {
        seen.add(a.supplier_id);
        ids.add(a.id);
      }
    }
    return ids;
  }, [data]);
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Assessments</h1>
          <p>
            Supplier risk assessments. The app suggests an overall risk from the dimension scores; a different final risk needs a reason. Risk, evidence confidence and part
            criticality are kept separate.
          </p>
        </div>
        {can(user, "analyst") && <button onClick={() => setShow(!show)}>{show ? "Close form" : "New assessment"}</button>}
      </div>
      <ErrorBox error={error} />
      {show && data && suppliers && (
        <NewAssessment
          dims={data.dimensions}
          reviewDays={data.review_days}
          suppliers={suppliers}
          sites={meta.sites}
          today={meta.today}
          onSaved={() => {
            setShow(false);
            reload();
          }}
        />
      )}
      <Card>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Date</th>
                <th>Supplier / site</th>
                <th>
                  Suggested <Help term="suggestedRisk" />
                </th>
                <th>Final risk</th>
                <th>Evidence confidence</th>
                <th>Highest dimensions</th>
                <th>
                  Next review <Help term="review" />
                </th>
                <th>Assessor</th>
              </tr>
            </thead>
            <tbody>
              {data?.items.map((a: any) => (
                <tr key={a.id} className={latest.has(a.id) ? "" : "muted"}>
                  <td>{fmt.date(a.assessed_on)}</td>
                  <td>
                    <Link to={`/suppliers/${a.supplier_id}`}>{a.supplier_name}</Link> <span className="muted">{a.site_code}</span>
                  </td>
                  <td>{a.suggested_risk ? <Badge value={a.suggested_risk} tone="gray" /> : <span className="muted small">—</span>}</td>
                  <td>
                    <Badge value={a.assessed_risk} /> {a.overridden && <Badge value="overridden" tone="amber" title={a.override_reason} />}
                  </td>
                  <td>
                    <Badge value={a.evidence_confidence} tone="gray" />
                  </td>
                  <td className="small">
                    {Object.entries(a.dimensions)
                      .filter(([, v]: any) => v.score >= 4)
                      .map(([k, v]: any) => `${DIM_LABEL[k]} ${v.score}`)
                      .join(", ") || "—"}
                  </td>
                  <td>{latest.has(a.id) ? <ReviewBadge {...reviewOf(a, meta.today)} /> : <span className="small">superseded</span>}</td>
                  <td>{a.assessor}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}

function reviewOf(a: any, today: string) {
  const days = Math.round((new Date(a.next_review_due + "T00:00:00").getTime() - new Date(today + "T00:00:00").getTime()) / 86400000);
  return { status: days < 0 ? "overdue" : days <= 30 ? "due_soon" : "ok", due: a.next_review_due, days };
}

function NewAssessment({ dims, reviewDays, suppliers, sites, today, onSaved }: any) {
  const toast = useToast();
  const [f, setF] = useState<any>({
    supplier_id: "",
    site_id: "",
    assessed_on: today,
    assessed_risk: "medium",
    evidence_confidence: "medium",
    summary: "",
    override_reason: "",
    next_review_due: "",
    dimensions: Object.fromEntries(dims.map((d: string) => [d, { score: 3, confidence: "medium", evidence: "" }])),
  });
  const [riskTouched, setRiskTouched] = useState(false);
  const [sug, setSug] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const setDim = (d: string, k: string, v: any) => setF({ ...f, dimensions: { ...f.dimensions, [d]: { ...f.dimensions[d], [k]: v } } });
  const scoresKey = useDebounced(JSON.stringify(Object.fromEntries(dims.map((d: string) => [d, f.dimensions[d].score]))), 200);
  useEffect(() => {
    api
      .post("/api/assessments/suggest", { dimensions: f.dimensions })
      .then((r) => {
        setSug(r);
        if (!riskTouched) setF((x: any) => ({ ...x, assessed_risk: r.suggested_risk }));
      })
      .catch(() => setSug(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scoresKey]);
  const overridden = !!sug && f.assessed_risk !== sug.suggested_risk;
  const reasonOk = !overridden || f.override_reason.trim().length >= 10;
  const policyDue = f.assessed_on ? addDays(f.assessed_on, reviewDays[f.assessed_risk]) : "";
  const dueOk = !f.next_review_due || (f.next_review_due > f.assessed_on && f.next_review_due <= policyDue);
  const save = async () => {
    setErr(null);
    try {
      await api.post("/api/assessments", {
        ...f,
        supplier_id: Number(f.supplier_id),
        site_id: f.site_id ? Number(f.site_id) : null,
        override_reason: overridden ? f.override_reason : null,
        next_review_due: f.next_review_due || null,
      });
      toast("ok", overridden ? `Assessment saved with final risk ${f.assessed_risk} (suggested ${sug.suggested_risk}).` : "Assessment saved.");
      onSaved();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <Card title="New assessment">
      <div className="form-row">
        <Field label="Supplier">
          <select value={f.supplier_id} onChange={(e) => setF({ ...f, supplier_id: e.target.value, site_id: "" })}>
            <option value="">Select…</option>
            {suppliers.map((s: any) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Site (optional)">
          <select value={f.site_id} onChange={(e) => setF({ ...f, site_id: e.target.value })}>
            <option value="">Whole supplier</option>
            {sites
              .filter((s: any) => String(s.supplier_id) === String(f.supplier_id))
              .map((s: any) => (
                <option key={s.id} value={s.id}>
                  {s.code}
                </option>
              ))}
          </select>
        </Field>
        <Field label="Date">
          <input type="date" value={f.assessed_on} onChange={(e) => setF({ ...f, assessed_on: e.target.value })} />
        </Field>
      </div>
      <div className="table-wrap">
        <table className="dense">
          <thead>
            <tr>
              <th>Dimension</th>
              <th>Weight</th>
              <th>Risk score (1 low – 5 high)</th>
              <th>Evidence confidence</th>
              <th>Evidence / source</th>
            </tr>
          </thead>
          <tbody>
            {dims.map((d: string) => (
              <tr key={d}>
                <td>{DIM_LABEL[d]}</td>
                <td className="muted small">{sug ? `×${sug.weights[d]}` : ""}</td>
                <td>
                  <select value={f.dimensions[d].score} onChange={(e) => setDim(d, "score", Number(e.target.value))}>
                    {[1, 2, 3, 4, 5].map((n) => (
                      <option key={n}>{n}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <select value={f.dimensions[d].confidence} onChange={(e) => setDim(d, "confidence", e.target.value)}>
                    {["high", "medium", "low"].map((n) => (
                      <option key={n}>{n}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <input style={{ width: "100%" }} value={f.dimensions[d].evidence} onChange={(e) => setDim(d, "evidence", e.target.value)} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {sug && <SuggestBox sug={sug} overridden={overridden} />}

      <div className="form-row" style={{ marginTop: 10 }}>
        <Field label={<>Final overall risk {!riskTouched && <span className="muted small">(follows the suggestion)</span>}</>}>
          <select
            value={f.assessed_risk}
            onChange={(e) => {
              setRiskTouched(true);
              setF({ ...f, assessed_risk: e.target.value });
            }}
          >
            {RISKS.map((n) => (
              <option key={n} value={n}>
                {n}
                {sug && n === sug.suggested_risk ? " (suggested)" : ""}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Overall evidence confidence">
          <select value={f.evidence_confidence} onChange={(e) => setF({ ...f, evidence_confidence: e.target.value })}>
            {["high", "medium", "low"].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </Field>
        <Field
          label={
            <>
              Next review <Help term="review" />
            </>
          }
          hint={`${f.assessed_risk} risk: every ${reviewDays[f.assessed_risk]} days, so by ${fmt.date(policyDue)} at the latest. You can set an earlier date.`}
        >
          <input type="date" value={f.next_review_due || policyDue} max={policyDue} onChange={(e) => setF({ ...f, next_review_due: e.target.value === policyDue ? "" : e.target.value })} />
        </Field>
      </div>
      {overridden && (
        <Field label={`Why is the final risk ${f.assessed_risk} rather than the suggested ${sug.suggested_risk}? (required)`}>
          <textarea
            value={f.override_reason}
            onChange={(e) => setF({ ...f, override_reason: e.target.value })}
            placeholder="e.g. Sole source with an open customer escalation that the scores don't capture"
          />
          {!reasonOk && <div className="muted small">At least 10 characters. The reason is kept with the assessment and in the audit log.</div>}
        </Field>
      )}
      {!dueOk && <ErrorBox error={`The next review must be after the assessment date and no later than ${policyDue}.`} />}
      <Field label="Summary">
        <textarea value={f.summary} onChange={(e) => setF({ ...f, summary: e.target.value })} />
      </Field>
      <ErrorBox error={err} />
      <button className="primary" style={{ marginTop: 8 }} disabled={!f.supplier_id || !reasonOk || !dueOk} onClick={save}>
        Save assessment
      </button>
    </Card>
  );
}

function SuggestBox({ sug, overridden }: { sug: any; overridden: boolean }) {
  const pos = ((Math.min(Math.max(sug.score, 1), 5) - 1) / 4) * 100;
  return (
    <div className={`suggest-box ${overridden ? "overridden" : ""}`}>
      <div className="suggest-head">
        <span>
          Suggested overall risk <Help term="suggestedRisk" />
        </span>
        <Badge value={sug.suggested_risk} />
        <span className="score">{sug.score}</span>
        <span className="muted small">weighted average of the 7 scores</span>
        {overridden && <Badge value="your final risk differs" tone="amber" />}
      </div>
      <div className="score-bar" aria-hidden>
        <span className="pin" style={{ left: `${pos}%` }} />
      </div>
      <div className="score-scale">
        {[
          [1, "1 low"],
          [2, "2 medium"],
          [3, "3 high"],
          [3.75, "3.75 critical"],
          [5, "5"],
        ].map(([v, l]) => (
          <span key={l as string} style={{ left: `${(((v as number) - 1) / 4) * 100}%` }}>
            {l}
          </span>
        ))}
      </div>
      <p className="small" style={{ marginBottom: 0 }}>
        Biggest contributors: {sug.drivers.map((d: any) => `${DIM_LABEL[d.dimension]} ${d.score}${d.weight !== 1 ? ` (×${d.weight})` : ""}`).join(", ")}.
        {sug.floor && (
          <>
            {" "}
            <strong>
              Raised from {sug.band_by_average} to {sug.suggested_risk}
            </strong>{" "}
            because {sug.floor}: a single very bad dimension is never averaged away.
          </>
        )}
      </p>
    </div>
  );
}
