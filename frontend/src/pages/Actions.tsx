import { useState } from "react";
import { Link } from "react-router-dom";
import { api, fmt, qs } from "../api";
import { Badge, Card, ErrorBox, Field, useLoad } from "../components";
import { can, useUser } from "../ctx";
import type { ActionIn, ActionOut, ActionPage, SupplierRow } from "../types";
import { Chips, Empty, Help, Modal, Pager, SearchBox, Skeleton, useToast } from "../ui";

const PAGE = 25;

export const SOURCE_LABEL: Record<string, string> = {
  manual: "Manual",
  certificate: "Certificate expiry",
  reassessment: "Reassessment due",
  first_assessment: "Never assessed",
  corrective_action: "Corrective action",
  financial: "Financial health",
  country: "Country risk",
  supplier_response: "No answer from supplier",
};
const SOURCE_TONE: Record<string, string> = { corrective_action: "red", financial: "red", country: "red", supplier_response: "amber", manual: "gray", certificate: "amber", reassessment: "blue", first_assessment: "blue" };

export function DueBadge({ a }: { a: ActionOut }) {
  if (a.status !== "open" || a.days_to_due === null) return null;
  if (a.overdue) return <Badge value={`${-a.days_to_due} d overdue`} tone="red" />;
  if (a.days_to_due === 0) return <Badge value="due today" tone="amber" />;
  if (a.days_to_due <= 7) return <Badge value={`in ${a.days_to_due} d`} tone="amber" />;
  return null;
}

type Verb = "complete" | "assign" | "reschedule";

/** Supplier actions with complete / reassign / reschedule. Used on the Actions page and supplier profiles. */
export function ActionsTable({ items, onChanged, showSupplier = true }: { items: ActionOut[]; onChanged: () => void; showSupplier?: boolean }) {
  const { user } = useUser();
  const [act, setAct] = useState<{ verb: Verb; a: ActionOut } | null>(null);
  const edit = can(user, "analyst");
  if (items.length === 0)
    return (
      <Empty icon="✓" title="No actions here">
        Expiring certificates and reassessments that come due appear here automatically.
      </Empty>
    );
  return (
    <>
      <div className="table-wrap">
        <table className="dense actions-table">
          <thead>
            <tr>
              <th>Action</th>
              {showSupplier && <th>Supplier</th>}
              <th>
                Source <Help term="autoAction" />
              </th>
              <th>Owner</th>
              <th>Due</th>
              <th>Status</th>
              {edit && <th />}
            </tr>
          </thead>
          <tbody>
            {items.map((a) => (
              <tr key={a.id} className={a.overdue ? "row-late" : ""}>
                <td>
                  {a.title}
                  {a.status === "done" && (
                    <div className="muted small">
                      Closed by {a.closed_by === "system" ? "the system" : a.closed_by} {a.closed_at && fmt.date(a.closed_at)}
                      {a.close_note && <> — {a.close_note}</>}
                    </div>
                  )}
                </td>
                {showSupplier && (
                  <td>
                    {a.supplier_id ? <Link to={`/suppliers/${a.supplier_id}`}>{a.supplier_name}</Link> : "—"} <span className="muted small">{a.site_code}</span>
                  </td>
                )}
                <td>
                  <Badge value={SOURCE_LABEL[a.source] ?? a.source} tone={SOURCE_TONE[a.source] ?? "gray"} />
                  {a.created_by === "system" && <div className="muted small">created automatically</div>}
                </td>
                <td>{a.owner}</td>
                <td style={{ whiteSpace: "nowrap" }}>
                  {fmt.date(a.due_date)} <DueBadge a={a} />
                </td>
                <td>
                  <Badge value={a.status} tone={a.status === "done" ? "green" : "blue"} />
                </td>
                {edit && (
                  <td style={{ whiteSpace: "nowrap" }}>
                    {a.status === "open" && (
                      <>
                        {a.source === "corrective_action" ? (
                          <Link className="small-btn primary" to={`/corrective-actions?q=${a.title.split(":")[0]}`}>
                            Open
                          </Link>
                        ) : (
                          <button className="small-btn primary" onClick={() => setAct({ verb: "complete", a })}>
                            Done
                          </button>
                        )}{" "}
                        <button className="small-btn" onClick={() => setAct({ verb: "assign", a })}>
                          Reassign
                        </button>{" "}
                        <button className="small-btn" onClick={() => setAct({ verb: "reschedule", a })}>
                          New date
                        </button>
                      </>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {act && (
        <ActionModal
          verb={act.verb}
          a={act.a}
          onClose={() => setAct(null)}
          onDone={() => {
            setAct(null);
            onChanged();
          }}
        />
      )}
    </>
  );
}

function ActionModal({ verb, a, onClose, onDone }: { verb: Verb; a: ActionOut; onClose: () => void; onDone: () => void }) {
  const { meta } = useUser();
  const toast = useToast();
  const [note, setNote] = useState("");
  const [owner, setOwner] = useState(a.owner);
  const [due, setDue] = useState(a.due_date ?? meta.today);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const title = { complete: "Mark action done", assign: "Reassign action", reschedule: "Change due date" }[verb];
  const ok = verb === "complete" ? note.trim().length >= 3 : verb === "assign" ? owner && owner !== a.owner : note.trim().length >= 3 && due && due !== a.due_date;
  const submit = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.post(`/api/actions/${a.id}/${verb}`, verb === "assign" ? { owner } : verb === "reschedule" ? { due_date: due, note } : { note });
      toast("ok", verb === "complete" ? "Action closed." : verb === "assign" ? `Assigned to ${owner}.` : "Due date changed.");
      onDone();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title={title}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!ok || busy} onClick={submit}>
            {verb === "complete" ? "Mark done" : "Save"}
          </button>
        </>
      }
    >
      <p style={{ marginTop: 0 }}>
        <strong>{a.title}</strong>
        <br />
        <span className="muted small">
          {a.supplier_name} · owner {a.owner} · due {fmt.date(a.due_date)}
        </span>
      </p>
      {verb === "complete" && a.source !== "manual" && (
        <p className="note">
          The system closes this by itself when the condition goes away (a renewed certificate is imported, or a new assessment is saved). Close it by hand only if it was handled some other way.
        </p>
      )}
      {verb === "assign" && (
        <Field label="New owner">
          <select value={owner} onChange={(e) => setOwner(e.target.value)}>
            {meta.users
              .filter((u: any) => u.role !== "viewer")
              .map((u: any) => (
                <option key={u.username} value={u.username}>
                  {u.display_name} ({u.username})
                </option>
              ))}
          </select>
        </Field>
      )}
      {verb === "reschedule" && (
        <Field label="New due date">
          <input type="date" value={due} onChange={(e) => setDue(e.target.value)} />
        </Field>
      )}
      {verb !== "assign" && (
        <Field label={verb === "complete" ? "What was done" : "Why the date changes"}>
          <textarea value={note} onChange={(e) => setNote(e.target.value)} autoFocus />
        </Field>
      )}
      <ErrorBox error={err} />
    </Modal>
  );
}

export function NewActionModal({ supplier, onClose, onDone }: { supplier?: { id: number; name: string }; onClose: () => void; onDone: () => void }) {
  const { meta, user } = useUser();
  const toast = useToast();
  const suppliers = useLoad<SupplierRow[]>(supplier ? null : "/api/suppliers").data;
  const [f, setF] = useState({ supplier_id: String(supplier?.id ?? ""), site_id: "", title: "", owner: user!.username, due_date: meta.today as string });
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    setErr(null);
    try {
      const body: ActionIn = { ...f, supplier_id: Number(f.supplier_id), site_id: f.site_id ? Number(f.site_id) : null };
      await api.post("/api/actions", body);
      toast("ok", "Action added.");
      onDone();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <Modal
      title={supplier ? `New action for ${supplier.name}` : "New supplier action"}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!f.supplier_id || f.title.trim().length < 5} onClick={save}>
            Add action
          </button>
        </>
      }
    >
      {!supplier && (
        <Field label="Supplier">
          <select value={f.supplier_id} onChange={(e) => setF({ ...f, supplier_id: e.target.value, site_id: "" })}>
            <option value="">Select…</option>
            {suppliers?.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </Field>
      )}
      <Field label="Site (optional)">
        <select value={f.site_id} onChange={(e) => setF({ ...f, site_id: e.target.value })}>
          <option value="">Whole supplier</option>
          {meta.sites
            .filter((s: any) => String(s.supplier_id) === String(f.supplier_id))
            .map((s: any) => (
              <option key={s.id} value={s.id}>
                {s.code}
              </option>
            ))}
        </select>
      </Field>
      <Field label="What needs doing">
        <input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} placeholder="e.g. Obtain business continuity plan" />
      </Field>
      <div className="form-row">
        <Field label="Owner">
          <select value={f.owner} onChange={(e) => setF({ ...f, owner: e.target.value })}>
            {meta.users
              .filter((u: any) => u.role !== "viewer")
              .map((u: any) => (
                <option key={u.username} value={u.username}>
                  {u.display_name}
                </option>
              ))}
          </select>
        </Field>
        <Field label="Due">
          <input type="date" value={f.due_date} onChange={(e) => setF({ ...f, due_date: e.target.value })} />
        </Field>
      </div>
      <ErrorBox error={err} />
    </Modal>
  );
}

export default function Actions() {
  const { user, refresh } = useUser();
  const [view, setView] = useState("mine");
  const [source, setSource] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [adding, setAdding] = useState(false);
  const url =
    "/api/actions" +
    qs({
      status: view === "done" ? "done" : "open",
      owner: view === "mine" ? user!.username : "",
      overdue: view === "overdue",
      source,
      q,
      limit: PAGE,
      offset,
    });
  const { data, error, reload } = useLoad<ActionPage>(url, [url]);
  const changed = () => {
    reload();
    refresh();
  };
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setOffset(0);
  };
  const c = data?.counts;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Supplier actions</h1>
          <p>Follow-ups on suppliers. Expiring certificates, reassessments coming due and critical suppliers never assessed are added automatically, and closed automatically when resolved.</p>
        </div>
        {can(user, "analyst") && (
          <button className="primary" onClick={() => setAdding(true)}>
            + New action
          </button>
        )}
      </div>
      <ErrorBox error={error} />
      <div className="filters">
        <SearchBox value={q} onChange={reset(setQ)} placeholder="Search action or supplier…" label="Search actions" />
        <Chips
          value={view}
          onChange={(v) => reset(setView)(v || "mine")}
          options={[
            { value: "mine", label: "Mine", count: c?.mine },
            { value: "open", label: "All open", count: c?.open },
            { value: "overdue", label: "Overdue", count: c?.overdue, tone: "red" },
            { value: "done", label: "Done" },
          ]}
        />
        <Chips value={source} onChange={reset(setSource)} options={Object.entries(SOURCE_LABEL).map(([value, label]) => ({ value, label }))} />
      </div>
      <Card>
        {data ? (
          <>
            <ActionsTable items={data.items} onChanged={changed} />
            <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
          </>
        ) : (
          <Skeleton />
        )}
      </Card>
      {adding && (
        <NewActionModal
          onClose={() => setAdding(false)}
          onDone={() => {
            setAdding(false);
            changed();
          }}
        />
      )}
    </>
  );
}
