// The supplier portal: what a supplier sees when they open the link their buyer sent.
// It never uses the internal identity: the only credential is the link token, kept in this tab's
// sessionStorage and sent as X-Portal-Token. The token travels in the URL fragment (#t=...), which
// browsers never send to a server, and is removed from the address bar on load.
import { useCallback, useEffect, useState } from "react";
import { fmt } from "../api";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

const KEY = "portalToken";

function takeToken(): string | null {
  const m = window.location.hash.match(/[#&]t=([A-Za-z0-9_-]+)/);
  if (m) {
    sessionStorage.setItem(KEY, m[1]);
    window.history.replaceState(null, "", window.location.pathname);
  }
  return sessionStorage.getItem(KEY);
}

async function call<T = Any>(token: string, method: string, url: string, body?: unknown): Promise<T> {
  const r = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json", "X-Portal-Token": token },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await r.text();
  if (!r.ok) {
    let msg = text;
    try {
      const j = JSON.parse(text);
      msg = typeof j.detail === "string" ? j.detail : Array.isArray(j.detail) ? j.detail.map((d: Any) => d.msg).join("; ") : text;
    } catch {
      /* plain text */
    }
    const e = new Error(msg) as Error & { status: number };
    e.status = r.status;
    throw e;
  }
  return JSON.parse(text) as T;
}

export default function PortalApp() {
  const [token] = useState(takeToken);
  const [me, setMe] = useState<Any | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tab, setTab] = useState<"orders" | "survey">("orders");
  const [note, setNote] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const api = useCallback((method: string, url: string, body?: unknown) => call(token ?? "", method, url, body), [token]);

  useEffect(() => {
    if (!token) return;
    api("GET", "/api/portal/me").then(setMe).catch((e) => setErr(e.message));
  }, [token, api]);
  useEffect(() => {
    if (!note) return;
    const t = setTimeout(() => setNote(null), note.kind === "error" ? 7000 : 4000);
    return () => clearTimeout(t);
  }, [note]);

  if (!token || err) {
    return (
      <div className="portal">
        <div className="portal-card portal-gate">
          <h1>Supplier portal</h1>
          <p className="error-box">{err ?? "Open this page with the link your buyer sent you."}</p>
          <p className="muted">Links expire, and a buyer can withdraw one. If yours no longer works, reply to the last reminder e-mail and ask for a new link.</p>
        </div>
      </div>
    );
  }
  if (!me) return <div className="portal"><p className="muted">Loading…</p></div>;
  return (
    <div className="portal">
      <header className="portal-head">
        <div>
          <small>Supplier portal</small>
          <h1>{me.supplier}</h1>
          <span className="muted small">
            {me.sites.map((s: Any) => `${s.code} (${s.city})`).join(" · ")}
            {me.buyer && <> · your buyer: {me.buyer}</>}
          </span>
        </div>
        <div className="muted small" style={{ textAlign: "right" }}>
          Link for {me.link.label}
          <br />
          valid until {fmt.date(me.link.expires_on)}
          <br />
          <button
            className="small-btn"
            onClick={() => {
              sessionStorage.removeItem(KEY);
              window.location.reload();
            }}
          >
            Leave
          </button>
        </div>
      </header>
      <nav className="tabs">
        <button className={tab === "orders" ? "active" : ""} onClick={() => setTab("orders")}>
          Order lines
        </button>
        <button className={tab === "survey" ? "active" : ""} onClick={() => setTab("survey")}>
          Capacity survey
        </button>
      </nav>
      {tab === "orders" ? <Orders api={api} say={setNote} /> : <Surveys api={api} say={setNote} />}
      {note && (
        <div className="toasts" role="status" aria-live="polite">
          <div className={`toast ${note.kind}`} onClick={() => setNote(null)}>
            <span className="toast-icon">{note.kind === "ok" ? "✓" : "!"}</span>
            <span>{note.text}</span>
          </div>
        </div>
      )}
    </div>
  );
}

type Api = (method: string, url: string, body?: unknown) => Promise<Any>;
type Say = (n: { kind: "ok" | "error"; text: string }) => void;

// ============================================================================ order lines

function Orders({ api, say }: { api: Api; say: Say }) {
  const [rows, setRows] = useState<Any[] | null>(null);
  const [moving, setMoving] = useState<number | null>(null);
  const [date, setDate] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => api("GET", "/api/portal/po-lines").then(setRows).catch((e) => say({ kind: "error", text: e.message })), [api, say]);
  useEffect(() => {
    load();
  }, [load]);
  const send = async (po: Any, kind: "confirm" | "new-date") => {
    setBusy(true);
    try {
      await api("POST", `/api/portal/po-lines/${po.id}/${kind}`, kind === "confirm" ? undefined : { new_date: date, reason });
      say({ kind: "ok", text: kind === "confirm" ? `${po.po_number}/${po.line_number} confirmed for ${fmt.date(po.commit_date)}. Thank you.` : `New date sent for ${po.po_number}/${po.line_number}. Thank you.` });
      setMoving(null);
      setDate("");
      setReason("");
      load();
    } catch (e: Any) {
      say({ kind: "error", text: e.message });
    } finally {
      setBusy(false);
    }
  };
  if (!rows) return <p className="muted">Loading…</p>;
  const todo = rows.filter((r) => r.needs);
  return (
    <>
      <p className="portal-intro">
        {todo.length ? (
          <>
            <strong>{todo.length} line{todo.length > 1 ? "s need" : " needs"} your answer.</strong> Confirm the date if you will ship on time, or give a new
            date and a short reason. Your answer reaches the buyer straight away.
          </>
        ) : (
          <>Nothing needs your answer right now. You can still give a new date for any open line.</>
        )}
      </p>
      {rows.length === 0 && <p className="muted">No open order lines.</p>}
      <div className="portal-lines">
        {rows.map((po) => (
          <div key={po.id} className={`portal-line ${po.needs ? `needs-${po.needs}` : ""}`}>
            <div className="portal-line-main">
              <div>
                <strong>
                  {po.po_number}/{po.line_number}
                </strong>{" "}
                · {po.part_number} <span className="muted">{po.description}</span>
              </div>
              <div className="small">
                {fmt.n(po.qty)} {po.uom} to {po.ship_to} · ordered {fmt.date(po.order_date)} · from {po.site_code}
              </div>
              <div className="portal-date">
                Delivery date: <strong>{po.commit_date ? fmt.date(po.commit_date) : "not given"}</strong>{" "}
                {po.in_transit ? (
                  <span className="badge blue">in transit</span>
                ) : po.needs === "new_date" ? (
                  <span className="badge red">this date has passed: please give a new one</span>
                ) : po.needs === "confirm" ? (
                  <span className="badge amber">please confirm</span>
                ) : (
                  <span className="badge green">confirmed</span>
                )}
              </div>
              {po.last_response && (
                <div className="muted small">
                  Your last answer {fmt.dt(po.last_response.at)}: {po.last_response.kind === "confirm" ? "confirmed" : `new date ${fmt.date(po.last_response.new_date)}`}
                  {po.last_response.reason && ` (${po.last_response.reason})`}
                </div>
              )}
            </div>
            {!po.in_transit && (
              <div className="portal-line-actions">
                {po.needs === "confirm" && (
                  <button className="primary" disabled={busy} onClick={() => send(po, "confirm")}>
                    Confirm {po.commit_date ? fmt.date(po.commit_date) : ""}
                  </button>
                )}
                {moving !== po.id && (
                  <button
                    disabled={busy}
                    className={po.needs === "new_date" ? "primary" : ""}
                    onClick={() => {
                      setMoving(po.id);
                      setDate("");
                      setReason("");
                    }}
                  >
                    Give a new date
                  </button>
                )}
              </div>
            )}
            {moving === po.id && (
              <div className="portal-move">
                <label>
                  New delivery date
                  <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
                </label>
                <label className="grow">
                  Why does it change?
                  <input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} placeholder="e.g. press repair, material late from our supplier" />
                </label>
                <button className="primary" disabled={busy || !date || reason.trim().length < 5} onClick={() => send(po, "new-date")}>
                  Send
                </button>
                <button onClick={() => setMoving(null)}>Cancel</button>
              </div>
            )}
          </div>
        ))}
      </div>
    </>
  );
}

// ============================================================================ survey

function Surveys({ api, say }: { api: Api; say: Say }) {
  const [rows, setRows] = useState<Any[] | null>(null);
  const load = useCallback(() => api("GET", "/api/portal/surveys").then(setRows).catch((e) => say({ kind: "error", text: e.message })), [api, say]);
  useEffect(() => {
    load();
  }, [load]);
  if (!rows) return <p className="muted">Loading…</p>;
  const open = rows.find((s) => s.status === "sent" || s.status === "answered");
  if (!open) return <p className="portal-intro">No survey is waiting for you. Thank you for your earlier answers.</p>;
  return <SurveyForm key={open.id} s={open} api={api} say={say} onDone={load} />;
}

type PartAns = { source_id: number; capacity_per_week: string; utilisation_pct: string; lead_time_days: string };
type Sub = { name: string; city: string; country: string; material: string };

function SurveyForm({ s, api, say, onDone }: { s: Any; api: Api; say: Say; onDone: () => void }) {
  const prev = s.answers;
  const [parts, setParts] = useState<PartAns[]>(
    s.parts.map((p: Any) => {
      const a = prev?.parts?.find((x: Any) => x.source_id === p.source_id) ?? {};
      const v = (n: Any) => (n === null || n === undefined ? "" : String(n));
      return { source_id: p.source_id, capacity_per_week: v(a.capacity_per_week), utilisation_pct: v(a.utilisation_pct), lead_time_days: v(a.lead_time_days) };
    }),
  );
  const [bcp, setBcp] = useState({ has_plan: prev?.bcp?.has_plan ?? false, last_tested: prev?.bcp?.last_tested ?? "", alternate_site: prev?.bcp?.alternate_site ?? "" });
  const [subs, setSubs] = useState<Sub[]>(prev?.sub_suppliers ?? []);
  const [risks, setRisks] = useState(prev?.risks ?? "");
  const [busy, setBusy] = useState(false);
  const num = (v: string) => (v.trim() === "" ? null : Number(v));
  const setPart = (i: number, k: keyof PartAns, v: string) => setParts(parts.map((p, j) => (j === i ? { ...p, [k]: v } : p)));
  const setSub = (i: number, k: keyof Sub, v: string) => setSubs(subs.map((p, j) => (j === i ? { ...p, [k]: v } : p)));
  const submit = async () => {
    setBusy(true);
    try {
      await api("POST", `/api/portal/surveys/${s.id}/answer`, {
        parts: parts.map((p) => ({ source_id: p.source_id, capacity_per_week: num(p.capacity_per_week), utilisation_pct: num(p.utilisation_pct), lead_time_days: num(p.lead_time_days) })),
        bcp: { has_plan: bcp.has_plan, last_tested: bcp.last_tested || null, alternate_site: bcp.alternate_site },
        sub_suppliers: subs.filter((x) => x.name.trim()),
        risks,
      });
      say({ kind: "ok", text: "Thank you: your answers have been sent." });
      onDone();
    } catch (e: Any) {
      say({ kind: "error", text: e.message });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="portal-card">
      <h2>{s.title}</h2>
      <p className="muted">
        Please answer by <strong>{fmt.date(s.due_date)}</strong>
        {s.overdue && <span className="text-red"> (overdue)</span>}. It takes about five minutes. Leave a box empty if you do not know.
        {s.status === "answered" && <> You answered on {fmt.dt(s.answered_at)}; you can change your answers until the buyer reviews them.</>}
      </p>
      <h3>1. The parts you make for us</h3>
      <div className="table-wrap">
        <table className="dense">
          <thead>
            <tr>
              <th>Part</th>
              <th>Capacity per week</th>
              <th>How busy now (%)</th>
              <th>Lead time (days, order to delivery)</th>
            </tr>
          </thead>
          <tbody>
            {s.parts.map((p: Any, i: number) => (
              <tr key={p.source_id}>
                <td>
                  <strong>{p.part_number}</strong> <span className="muted small">{p.description}</span>
                  <div className="muted small">
                    from {p.site_code} to {p.ship_to}
                  </div>
                </td>
                <td>
                  <input type="number" min={0} aria-label={`Capacity per week for ${p.part_number} to ${p.ship_to}`} value={parts[i].capacity_per_week} onChange={(e) => setPart(i, "capacity_per_week", e.target.value)} />
                </td>
                <td>
                  <input type="number" min={0} max={100} aria-label={`Utilisation for ${p.part_number} to ${p.ship_to}`} value={parts[i].utilisation_pct} onChange={(e) => setPart(i, "utilisation_pct", e.target.value)} />
                </td>
                <td>
                  <input type="number" min={0} max={365} aria-label={`Lead time for ${p.part_number} to ${p.ship_to}`} value={parts[i].lead_time_days} onChange={(e) => setPart(i, "lead_time_days", e.target.value)} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h3>2. Business continuity</h3>
      <label className="check">
        <input type="checkbox" checked={bcp.has_plan} onChange={(e) => setBcp({ ...bcp, has_plan: e.target.checked })} />
        We have a written business continuity plan
      </label>
      <div className="portal-row">
        <label>
          Last tested
          <input type="date" value={bcp.last_tested} onChange={(e) => setBcp({ ...bcp, last_tested: e.target.value })} />
        </label>
        <label className="grow">
          Where could you make these parts if your site stopped?
          <input value={bcp.alternate_site} maxLength={200} onChange={(e) => setBcp({ ...bcp, alternate_site: e.target.value })} placeholder="Site and city, or leave empty" />
        </label>
      </div>
      <h3>3. Your own key suppliers</h3>
      <p className="muted small">Companies that supply the materials for these parts. This helps us see risks further up the chain.</p>
      {subs.map((x, i) => (
        <div key={i} className="portal-row">
          <input aria-label="Company" placeholder="Company" value={x.name} onChange={(e) => setSub(i, "name", e.target.value)} />
          <input aria-label="Material" placeholder="Material" value={x.material} onChange={(e) => setSub(i, "material", e.target.value)} />
          <input aria-label="City" placeholder="City" value={x.city} onChange={(e) => setSub(i, "city", e.target.value)} />
          <input aria-label="Country" placeholder="Country" value={x.country} onChange={(e) => setSub(i, "country", e.target.value)} />
          <button className="small-btn" onClick={() => setSubs(subs.filter((_, j) => j !== i))} aria-label="Remove">
            ×
          </button>
        </div>
      ))}
      {subs.length < 30 && (
        <button className="small-btn" onClick={() => setSubs([...subs, { name: "", city: "", country: "", material: "" }])}>
          + Add a supplier
        </button>
      )}
      <h3>4. Risks you see</h3>
      <textarea rows={3} maxLength={2000} value={risks} onChange={(e) => setRisks(e.target.value)} placeholder="Anything that could affect your deliveries to us in the next months" />
      <div className="portal-submit">
        <button className="primary" disabled={busy} onClick={submit}>
          {s.status === "answered" ? "Update my answers" : "Send my answers"}
        </button>
      </div>
    </div>
  );
}
