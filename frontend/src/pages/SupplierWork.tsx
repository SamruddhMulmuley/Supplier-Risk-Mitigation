// Batch 10, internal side: answers from the supplier portal, automatic chasing, capacity surveys,
// and the "Supplier portal" card on a supplier's profile.
import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, Field, Stat, useLoad } from "../components";
import { can, useUser } from "../ctx";
import { Chips, Drawer, Empty, Modal, Skeleton, useToast } from "../ui";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

const NEED_LABEL: Record<string, [string, string]> = {
  confirm: ["needs confirming", "amber"],
  new_date: ["date passed", "red"],
  survey: ["survey overdue", "amber"],
};
const MSG_TONE: Record<string, string> = { queued: "blue", written: "green", no_contact: "red" };
const MSG_LABEL: Record<string, string> = { queued: "ready to write", written: "written to outbox", no_contact: "no e-mail on file" };
const SURVEY_TONE: Record<string, string> = { sent: "blue", answered: "amber", reviewed: "green", cancelled: "gray" };

export default function SupplierWorkPage() {
  const { summary } = useUser();
  const c = summary?.counts ?? {};
  const [tab, setTab] = useState("responses");
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Supplier responses</h1>
          <p>
            Suppliers confirm or move delivery dates and answer capacity surveys themselves in the supplier portal. Reminders go out
            automatically for anything still waiting, and the buyer gets an action when a supplier stays silent.
          </p>
        </div>
      </div>
      <div className="filters">
        <Chips
          value={tab}
          onChange={(v) => setTab(v || "responses")}
          options={[
            { value: "responses", label: "Answers to enter", count: c.supplier_responses_new || undefined, tone: "red" },
            { value: "chasing", label: "Chasing" },
            { value: "surveys", label: "Surveys", count: c.surveys_to_review || undefined },
          ]}
        />
      </div>
      {tab === "responses" && <ResponsesTab />}
      {tab === "chasing" && <ChasingTab />}
      {tab === "surveys" && <SurveysTab />}
    </>
  );
}

// ============================================================================ answers

function ResponsesTab() {
  const { user, refresh } = useUser();
  const toast = useToast();
  const [view, setView] = useState("new");
  const { data, error, reload } = useLoad<Any[]>(`/api/supplier-responses?status=${view}`, [view]);
  const ack = async (r: Any) => {
    try {
      await api.post(`/api/supplier-responses/${r.id}/ack`);
      toast("ok", `${r.po} marked as entered in the ERP`);
      reload();
      refresh();
    } catch (e: Any) {
      toast("error", e.message);
    }
  };
  return (
    <Card
      title="Answers from the supplier portal"
      actions={
        <Chips
          value={view}
          onChange={(v) => setView(v || "new")}
          options={[
            { value: "new", label: "To enter" },
            { value: "all", label: "All" },
          ]}
        />
      }
    >
      <p className="muted small">
        The ERP stays the master. A new date shows here at once and the shortage and exception views use it straight away; enter it in the
        ERP too, then tick it off. If the next ERP file still carries the old date, the ERP date wins and the row says it is out of step.
      </p>
      <ErrorBox error={error} />
      {!data ? (
        <Skeleton />
      ) : data.length === 0 ? (
        <Empty icon="✓" title="Nothing to enter">
          Every answer from suppliers has been entered in the ERP.
        </Empty>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Supplier</th>
                <th>PO line</th>
                <th>Answer</th>
                <th>Reason</th>
                <th>ERP date now</th>
                <th>When</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.map((r) => (
                <tr key={r.id}>
                  <td>
                    <Link to={`/suppliers/${r.supplier_id}`}>{r.supplier}</Link>
                  </td>
                  <td>
                    <strong>{r.po}</strong>
                    <div className="muted small">
                      {r.part_number} → {r.plant_code} · buyer {r.buyer}
                    </div>
                  </td>
                  <td>
                    {r.kind === "confirm" ? (
                      <>
                        <Badge value="confirmed" tone="green" /> {fmt.date(r.new_date)}
                      </>
                    ) : (
                      <>
                        <Badge value="new date" tone={r.moved_days > 0 ? "red" : "blue"} /> {fmt.date(r.old_date)} → <strong>{fmt.date(r.new_date)}</strong>
                        {r.moved_days !== null && (
                          <div className={`small ${r.moved_days > 0 ? "text-red" : "muted"}`}>
                            {r.moved_days > 0 ? `${r.moved_days} d later` : `${-r.moved_days} d earlier`}
                          </div>
                        )}
                      </>
                    )}
                  </td>
                  <td className="small">{r.reason || <span className="muted">—</span>}</td>
                  <td>
                    {fmt.date(r.erp_date)}{" "}
                    {r.in_sync ? <Badge value="in step" tone="green" /> : <Badge value="ERP differs" tone="amber" title="The latest ERP file carries another date" />}
                  </td>
                  <td className="small">{fmt.dt(r.at)}</td>
                  <td>
                    {r.acknowledged_at ? (
                      <span className="muted small">
                        entered by {r.acknowledged_by}
                        <br />
                        {fmt.dt(r.acknowledged_at)}
                      </span>
                    ) : (
                      can(user, "analyst") && (
                        <button className="small-btn" onClick={() => ack(r)}>
                          Entered in ERP
                        </button>
                      )
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

// ============================================================================ chasing

function ChasingTab() {
  const { user, refresh } = useUser();
  const toast = useToast();
  const { data, error, reload } = useLoad<Any>("/api/chasing", []);
  const [msg, setMsg] = useState<Any | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (what: "run" | "write") => {
    setBusy(true);
    try {
      const r = await api.post<Any>(`/api/chasing/${what}`);
      toast("ok", what === "run" ? (r.created ? `${fmt.plural(r.created, "reminder")} prepared` : "Nothing new is due today") : `${fmt.plural(r.written, "reminder")} written to the outbox`);
      reload();
      refresh();
    } catch (e: Any) {
      toast("error", e.message);
    } finally {
      setBusy(false);
    }
  };
  if (!data) return error ? <ErrorBox error={error} /> : <Skeleton rows={6} />;
  const r = data.rules;
  const waiting = data.suppliers.reduce((n: number, s: Any) => n + s.waiting, 0);
  const escalated = data.suppliers.reduce((n: number, s: Any) => n + s.escalated, 0);
  return (
    <>
      <div className="stats">
        <Stat label="Items waiting on suppliers" value={waiting} sub={`${fmt.plural(data.suppliers.length, "supplier")}`} />
        <Stat label="Escalated to the buyer" value={escalated} sub={`after ${r.escalate_after} reminders`} tone={escalated ? "red" : ""} />
        <Stat label="Reminders ready to write" value={data.queued} sub="to the mail outbox" tone={data.queued ? "amber" : ""} />
      </div>
      <Card
        title="Who still owes an answer"
        actions={
          can(user, "analyst") && (
            <>
              <button disabled={busy} onClick={() => run("run")}>
                Check now
              </button>{" "}
              <button className="primary" disabled={busy || !data.queued} onClick={() => run("write")}>
                Write {data.queued || ""} to outbox
              </button>
            </>
          )
        }
      >
        <p className="muted small">
          A PO line is chased when it is still unconfirmed {r.confirm_after_days} days after ordering, or when its date has passed. Each
          supplier gets at most one e-mail a day listing everything it owes; the same item is chased again after {r.chase_every_days} days.
          After {r.escalate_after} reminders with no answer, the buyer gets an action to call. The app checks every time data is refreshed.
          No mail is sent from here: reminders are written as .eml files to <code>{data.outbox}</code> for your mail relay.
        </p>
        {data.suppliers.length === 0 ? (
          <Empty icon="✓" title="Nothing waiting">
            Every open PO line is confirmed and every survey is answered.
          </Empty>
        ) : (
          data.suppliers.map((s: Any) => (
            <div key={s.supplier_id} className="chase-supplier">
              <div className="chase-head">
                <Link to={`/suppliers/${s.supplier_id}`}>
                  <strong>{s.supplier}</strong>
                </Link>
                <span className="muted small">{s.contact_email || <span className="text-red">no e-mail on file</span>}</span>
                {!s.auto_chase && <Badge value="auto-chase off" tone="gray" />}
              </div>
              <table className="dense">
                <tbody>
                  {s.items.map((i: Any) => {
                    const [label, tone] = NEED_LABEL[i.kind];
                    return (
                      <tr key={i.key}>
                        <td style={{ width: 170 }}>
                          <strong>{i.ref}</strong>
                        </td>
                        <td>
                          <Badge value={label} tone={tone} /> <span className="small">{i.detail}</span>
                        </td>
                        <td style={{ width: 210 }} className="small">
                          {i.count === 0 ? (
                            <span className="muted">not chased yet</span>
                          ) : (
                            <span className={i.count >= r.escalate_after ? "text-red" : ""}>
                              {i.count} reminder{i.count > 1 ? "s" : ""}, last {fmt.date(i.last_chased)}
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ))
        )}
      </Card>
      <Card title="Reminders">
        {data.messages.length === 0 ? (
          <Empty title="No reminders yet" />
        ) : (
          <table className="dense">
            <thead>
              <tr>
                <th>Date</th>
                <th>Supplier</th>
                <th>To</th>
                <th>Items</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {data.messages.map((m: Any) => (
                <tr key={m.id} className="clickable" onClick={() => setMsg(m)}>
                  <td>{fmt.date(m.chase_date)}</td>
                  <td>{m.supplier}</td>
                  <td className="small">{m.to_email || "—"}</td>
                  <td>{m.items.length}</td>
                  <td>
                    <Badge value={MSG_LABEL[m.status] ?? m.status} tone={MSG_TONE[m.status]} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {msg && (
        <Modal title={msg.subject} onClose={() => setMsg(null)} width={640}>
          <p className="small muted">
            To {msg.to_email || "(no e-mail on file)"} · {fmt.date(msg.chase_date)} · {MSG_LABEL[msg.status] ?? msg.status}
            {msg.written_path && (
              <>
                <br />
                File: <code>{msg.written_path}</code>
              </>
            )}
          </p>
          <pre className="mail-body">{msg.body}</pre>
        </Modal>
      )}
    </>
  );
}

// ============================================================================ surveys

function SurveysTab() {
  const { user, refresh } = useUser();
  const toast = useToast();
  const { data, error, reload } = useLoad<Any[]>("/api/surveys", []);
  const { data: sups } = useLoad<Any>("/api/suppliers", []);
  const [open, setOpen] = useState<number | null>(null);
  const [sending, setSending] = useState(false);
  const [pick, setPick] = useState("");
  const [days, setDays] = useState(14);
  const list: Any[] = Array.isArray(sups) ? sups : sups?.items ?? [];
  const send = async () => {
    try {
      const x = await api.post<Any>("/api/surveys", { supplier_id: Number(pick), due_days: days });
      toast("ok", `Survey sent to ${x.supplier}: it shows in their portal`);
      setSending(false);
      setPick("");
      reload();
    } catch (e: Any) {
      toast("error", e.message);
    }
  };
  return (
    <>
      <Card
        title="Capacity and continuity surveys"
        actions={
          can(user, "analyst") && (
            <button className="primary" onClick={() => setSending(true)}>
              Send a survey
            </button>
          )
        }
      >
        <p className="muted small">
          Suppliers answer in the portal: capacity, how busy they are and lead time for each part they make for you, their continuity
          plan, and who supplies them. The answers are set against what the app already knows before you accept them.
        </p>
        <ErrorBox error={error} />
        {!data ? (
          <Skeleton />
        ) : data.length === 0 ? (
          <Empty title="No surveys yet" />
        ) : (
          <table>
            <thead>
              <tr>
                <th>Supplier</th>
                <th>Status</th>
                <th>Sent</th>
                <th>Due</th>
                <th>Answered</th>
                <th>Reviewed</th>
              </tr>
            </thead>
            <tbody>
              {data.map((x) => (
                <tr key={x.id} className="clickable" onClick={() => setOpen(x.id)}>
                  <td>
                    <strong>{x.supplier}</strong>
                  </td>
                  <td>
                    <Badge value={x.status === "answered" ? "to review" : x.status} tone={SURVEY_TONE[x.status]} />{" "}
                    {x.overdue && <Badge value="overdue" tone="red" />}
                  </td>
                  <td className="small">
                    {fmt.dt(x.sent_at)} by {x.sent_by}
                  </td>
                  <td>{fmt.date(x.due_date)}</td>
                  <td className="small">{fmt.dt(x.answered_at)}</td>
                  <td className="small">{x.reviewed_by ? `${x.reviewed_by}, ${fmt.dt(x.reviewed_at)}` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {sending && (
        <Modal
          title="Send a capacity and continuity survey"
          onClose={() => setSending(false)}
          footer={
            <>
              <button onClick={() => setSending(false)}>Cancel</button>
              <button className="primary" disabled={!pick} onClick={send}>
                Send
              </button>
            </>
          }
        >
          <Field label="Supplier">
            <select value={pick} onChange={(e) => setPick(e.target.value)}>
              <option value="">Pick a supplier…</option>
              {list.map((s: Any) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Answer within (days)">
            <input type="number" min={1} max={90} value={days} onChange={(e) => setDays(Number(e.target.value))} />
          </Field>
          <p className="muted small">The supplier sees it the next time they open their portal link. Make sure they have a link (supplier profile → Supplier portal).</p>
        </Modal>
      )}
      {open !== null && (
        <SurveyDrawer
          id={open}
          onClose={() => setOpen(null)}
          onChanged={() => {
            reload();
            refresh();
          }}
        />
      )}
    </>
  );
}

function SurveyDrawer({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const { user } = useUser();
  const toast = useToast();
  const { data: x, error, setData } = useLoad<Any>(`/api/surveys/${id}`, [id]);
  const [note, setNote] = useState("");
  const [site, setSite] = useState<Record<number, string>>({});
  const act = async (url: string, body: Any, ok: string) => {
    try {
      setData(await api.post(url, body));
      toast("ok", ok);
      onChanged();
    } catch (e: Any) {
      toast("error", e.message);
    }
  };
  const a = x?.answers;
  return (
    <Drawer title={x ? `${x.supplier}: ${x.title}` : "Survey"} onClose={onClose}>
      <ErrorBox error={error} />
      {!x ? (
        <Skeleton />
      ) : (
        <>
          <p>
            <Badge value={x.status === "answered" ? "to review" : x.status} tone={SURVEY_TONE[x.status]} /> due {fmt.date(x.due_date)}
            {x.answered_at && <> · answered {fmt.dt(x.answered_at)}</>}
          </p>
          {!a ? (
            <Empty title="Not answered yet">The supplier sees this survey in their portal.{x.overdue && " It is overdue and is being chased."}</Empty>
          ) : (
            <>
              <h4>Parts</h4>
              <table className="dense">
                <thead>
                  <tr>
                    <th>Part</th>
                    <th>Capacity / wk</th>
                    <th>Busy</th>
                    <th>Lead time</th>
                    <th>Your demand / wk</th>
                  </tr>
                </thead>
                <tbody>
                  {x.review.parts.map((p: Any) => (
                    <Fragment key={p.source_id}>
                      <tr>
                        <td>
                          <strong>{p.part_number}</strong>
                          <div className="muted small">
                            {p.site_code} → {p.ship_to}
                          </div>
                        </td>
                        <td>{fmt.n(p.capacity_per_week)}</td>
                        <td>{p.utilisation_pct === null || p.utilisation_pct === undefined ? "—" : `${p.utilisation_pct}%`}</td>
                        <td>
                          {p.lead_time_days ?? "—"} d
                          {p.lead_time_measured !== null && <div className="muted small">measured {p.lead_time_measured} d</div>}
                        </td>
                        <td>
                          {fmt.n(p.demand_per_week)}
                          {p.covers_pct !== null && <div className={`small ${p.covers_pct < 100 ? "text-red" : "muted"}`}>covers {p.covers_pct}%</div>}
                        </td>
                      </tr>
                      {p.notes.length > 0 && (
                        <tr>
                          <td colSpan={5}>
                            {p.notes.map((n: string) => (
                              <div key={n} className="survey-note">
                                ⚠ {n}
                              </div>
                            ))}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
              <h4>Business continuity</h4>
              <p>
                {a.bcp.has_plan ? <Badge value="has a plan" tone="green" /> : <Badge value="no plan" tone="red" />}{" "}
                {a.bcp.last_tested ? <>last tested {fmt.date(a.bcp.last_tested)}</> : <span className="muted">never tested</span>}
                {a.bcp.alternate_site && <> · fallback site: {a.bcp.alternate_site}</>}
              </p>
              <h4>Who supplies them</h4>
              {x.review.sub_suppliers.length === 0 ? (
                <p className="muted">None declared.</p>
              ) : (
                <table className="dense">
                  <tbody>
                    {x.review.sub_suppliers.map((s: Any) => (
                      <tr key={s.index}>
                        <td>
                          <strong>{s.name}</strong>
                          <div className="muted small">
                            {[s.material, s.city, s.country].filter(Boolean).join(" · ")}
                          </div>
                        </td>
                        <td>
                          {s.on_file ? (
                            <Badge value={`on file${s.tier2_code ? ` as ${s.tier2_code}` : ""}`} tone="green" />
                          ) : (
                            <Badge value="new to us" tone="amber" />
                          )}
                        </td>
                        <td style={{ textAlign: "right" }}>
                          {!s.on_file && can(user, "analyst") && (
                            <span className="inline-pick">
                              <select aria-label={`Site for ${s.name}`} value={site[s.index] ?? ""} onChange={(e) => setSite({ ...site, [s.index]: e.target.value })}>
                                <option value="">for site…</option>
                                {x.sites.map((st: Any) => (
                                  <option key={st.id} value={st.id}>
                                    {st.code}
                                  </option>
                                ))}
                              </select>
                              <button
                                className="small-btn"
                                disabled={!site[s.index]}
                                onClick={() =>
                                  act(`/api/surveys/${id}/tier2`, { index: s.index, site_id: Number(site[s.index]) }, `${s.name} added to the supply chain map as unverified`)
                                }
                              >
                                Add as tier-2
                              </button>
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {a.risks && (
                <>
                  <h4>Risks they see</h4>
                  <p className="quote">{a.risks}</p>
                </>
              )}
            </>
          )}
          {x.status === "reviewed" && (
            <p className="muted small">
              Reviewed by {x.reviewed_by} {fmt.dt(x.reviewed_at)}
              {x.review_note && <>: “{x.review_note}”</>}
            </p>
          )}
          {can(user, "analyst") && x.status === "answered" && (
            <div className="drawer-actions">
              <Field label="Review note (optional)">
                <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="What you agreed or will follow up" />
              </Field>
              <button className="primary" onClick={() => act(`/api/surveys/${id}/review`, { note }, "Survey marked as reviewed")}>
                Mark reviewed
              </button>
            </div>
          )}
          {can(user, "analyst") && x.status === "sent" && (
            <div className="drawer-actions">
              <button onClick={() => act(`/api/surveys/${id}/cancel`, {}, "Survey cancelled")}>Cancel survey</button>
            </div>
          )}
        </>
      )}
    </Drawer>
  );
}

// ============================================================================ supplier profile card

export function SupplierPortalCard({ supplierId, supplierName }: { supplierId: number; supplierName: string }) {
  const { user } = useUser();
  const toast = useToast();
  const { data, error, setData, reload } = useLoad<Any>(`/api/suppliers/${supplierId}/portal`, [supplierId]);
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState({ contact_name: "", contact_email: "" });
  const [making, setMaking] = useState(false);
  const [label, setLabel] = useState("");
  const [days, setDays] = useState(90);
  const [made, setMade] = useState<Any | null>(null);
  const analyst = can(user, "analyst");
  const save = async (body: Any, ok: string) => {
    try {
      setData(await api.patch(`/api/suppliers/${supplierId}/portal`, body));
      toast("ok", ok);
      setEditing(false);
    } catch (e: Any) {
      toast("error", e.message);
    }
  };
  const create = async () => {
    try {
      const r = await api.post<Any>(`/api/suppliers/${supplierId}/portal-links`, { label, days });
      setMade(r);
      setMaking(false);
      setLabel("");
      reload();
    } catch (e: Any) {
      toast("error", e.message);
    }
  };
  const revoke = async (l: Any) => {
    try {
      await api.post(`/api/portal-links/${l.id}/revoke`);
      toast("ok", `Link "${l.label}" revoked: it stops working at once`);
      reload();
    } catch (e: Any) {
      toast("error", e.message);
    }
  };
  if (!data) return error ? <ErrorBox error={error} /> : <Skeleton rows={3} />;
  const active = data.links.filter((l: Any) => l.state === "active");
  return (
    <Card
      title="Supplier portal"
      actions={
        analyst && (
          <button className="small-btn" onClick={() => setMaking(true)}>
            New portal link
          </button>
        )
      }
    >
      <div className="grid2">
        <div>
          <h4>Contact for reminders</h4>
          {editing ? (
            <div className="inline-form">
              <input aria-label="Contact name" placeholder="Name" value={form.contact_name} onChange={(e) => setForm({ ...form, contact_name: e.target.value })} />
              <input aria-label="Contact e-mail" placeholder="e-mail" value={form.contact_email} onChange={(e) => setForm({ ...form, contact_email: e.target.value })} />
              <button className="small-btn primary" onClick={() => save(form, "Contact saved")}>
                Save
              </button>
              <button className="small-btn" onClick={() => setEditing(false)}>
                Cancel
              </button>
            </div>
          ) : (
            <p>
              {data.contact_name || <span className="muted">no name</span>} · {data.contact_email || <span className="text-red">no e-mail: reminders cannot be sent</span>}{" "}
              {analyst && (
                <button
                  className="small-btn"
                  onClick={() => {
                    setForm({ contact_name: data.contact_name ?? "", contact_email: data.contact_email ?? "" });
                    setEditing(true);
                  }}
                >
                  Edit
                </button>
              )}
            </p>
          )}
          <label className="check">
            <input type="checkbox" disabled={!analyst} checked={data.auto_chase} onChange={(e) => save({ auto_chase: e.target.checked }, e.target.checked ? "Automatic reminders on" : "Automatic reminders off")} />
            Send automatic reminders
          </label>
          <h4>Waiting on {supplierName}</h4>
          {data.waiting.length === 0 ? (
            <p className="muted">Nothing: every open line is confirmed.</p>
          ) : (
            <ul className="plain-list">
              {data.waiting.map((i: Any) => (
                <li key={i.key}>
                  <Badge value={NEED_LABEL[i.kind][0]} tone={NEED_LABEL[i.kind][1]} /> <strong>{i.ref}</strong>{" "}
                  <span className="muted small">{i.count ? `${fmt.plural(i.count, "reminder")}` : "not chased yet"}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div>
          <h4>Links</h4>
          {data.links.length === 0 ? (
            <p className="muted">No link yet. Create one and send it to {supplierName}: it lets them confirm dates and answer surveys, nothing else.</p>
          ) : (
            <table className="dense">
              <tbody>
                {data.links.map((l: Any) => (
                  <tr key={l.id}>
                    <td>
                      <strong>{l.label}</strong>
                      <div className="muted small">
                        by {l.created_by} · until {fmt.date(l.expires_on)} · {l.last_used_at ? `last used ${fmt.dt(l.last_used_at)}` : "never used"}
                      </div>
                    </td>
                    <td>
                      <Badge value={l.state} tone={l.state === "active" ? "green" : "gray"} />
                    </td>
                    <td>
                      {analyst && l.state === "active" && (
                        <button className="small-btn" onClick={() => revoke(l)}>
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <h4>Continuity (from their last survey)</h4>
          {data.continuity ? (
            <p>
              {data.continuity.has_plan ? <Badge value="has a plan" tone="green" /> : <Badge value="no plan" tone="red" />}{" "}
              {data.continuity.last_tested ? `tested ${fmt.date(data.continuity.last_tested)}` : "never tested"}
              {data.continuity.alternate_site && ` · fallback: ${data.continuity.alternate_site}`}
              <span className="muted small"> · answered {fmt.dt(data.continuity_as_of)}</span>
            </p>
          ) : (
            <p className="muted">
              No survey answered yet{data.surveys.some((s: Any) => s.status === "sent") ? " (one is waiting)" : ""}.{" "}
              <Link to="/supplier-responses">Surveys</Link>
            </p>
          )}
        </div>
      </div>
      {making && (
        <Modal
          title={`New portal link for ${supplierName}`}
          onClose={() => setMaking(false)}
          footer={
            <>
              <button onClick={() => setMaking(false)}>Cancel</button>
              <button className="primary" disabled={label.trim().length < 3} onClick={create}>
                Create link
              </button>
            </>
          }
        >
          <Field label="Who is it for?" hint="e.g. the planner's name or the shared inbox">
            <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Planning team inbox" />
          </Field>
          <Field label="Works for (days)">
            <input type="number" min={1} max={365} value={days} onChange={(e) => setDays(Number(e.target.value))} />
          </Field>
          <p className="muted small">
            Anyone with the link can see {supplierName}'s open order lines and surveys and answer them. You can revoke it at any time.{" "}
            {active.length >= 4 && <strong>{active.length} of 5 links are active.</strong>}
          </p>
        </Modal>
      )}
      {made && (
        <Modal title="Portal link created" onClose={() => setMade(null)} width={600}>
          <p>
            Send this link to <strong>{made.label}</strong>. <strong>It is shown only now</strong>: the app keeps a fingerprint of it, not the link itself.
          </p>
          <div className="copy-row">
            <input readOnly value={made.url} onFocus={(e) => e.target.select()} aria-label="Portal link" />
            <button
              className="primary"
              onClick={() => {
                navigator.clipboard?.writeText(made.url).then(
                  () => toast("ok", "Link copied"),
                  () => toast("error", "Copy failed: select the text and copy it"),
                );
              }}
            >
              Copy
            </button>
          </div>
          <p className="muted small">Works until {fmt.date(made.expires_on)}.</p>
        </Modal>
      )}
    </Card>
  );
}
