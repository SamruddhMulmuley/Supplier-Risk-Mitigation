import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, fmt, qs } from "../api";
import { Badge, Card, ErrorBox, Field, Stat, useLoad } from "../components";
import { can, useUser } from "../ctx";
import type { CarOut, CarPage, ContainmentOut, ContainmentPage, Downstream } from "../types";
import { Chips, Empty, Help, Modal, Pager, SearchBox, Skeleton, useToast } from "../ui";
import { CustomersCard } from "./Chain";

const PAGE = 25;
const SEV_TONE: Record<string, string> = { critical: "red", major: "amber", minor: "gray" };
const CN_TONE: Record<string, string> = { open: "red", contained: "amber", closed: "gray" };
const DISP_LABEL: Record<string, string> = { use_as_is: "Use as is (deviation)", sort: "Sort", scrap: "Scrap", return: "Return to supplier" };
const STATE_TONE: Record<string, string> = {
  "to hold": "red", held: "amber", "on existing hold": "amber", consumed: "gray",
  use_as_is: "blue", sort: "green", scrap: "gray", return: "gray",
};

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Any = any;

function Sev({ s }: { s: string }) {
  return <Badge value={s} tone={SEV_TONE[s] ?? "gray"} />;
}

export function CnStatus({ s }: { s: string }) {
  return <Badge value={s} tone={CN_TONE[s] ?? "gray"} />;
}

export function StageBadge({ c }: { c: CarOut }) {
  const tone = c.stage === "closed" ? "green" : c.stage === "cancelled" ? "gray" : c.overdue ? "red" : "blue";
  return <Badge value={c.stage_label} tone={tone} />;
}

function DueText({ c }: { c: CarOut }) {
  if (c.days_to_due === null) return <span className="muted">—</span>;
  if (c.overdue) return <Badge value={`${-c.days_to_due} d overdue`} tone="red" />;
  if (c.days_to_due === 0) return <Badge value="due today" tone="amber" />;
  return (
    <span>
      {fmt.date(c.stage_due)} <span className="muted small">in {c.days_to_due} d</span>
    </span>
  );
}

function users(meta: Any) {
  return meta.users.filter((u: Any) => u.role !== "viewer");
}

// ============================================================================ containment list

export function ContainmentTable({ items, showPart = true }: { items: ContainmentOut[]; showPart?: boolean }) {
  if (!items.length) return <Empty icon="✓" title="No containments here" />;
  return (
    <div className="table-wrap">
      <table className="dense">
        <thead>
          <tr>
            <th>Containment</th>
            {showPart && <th>Part</th>}
            <th>Supplier site</th>
            <th>Status</th>
            <th className="num">Lots</th>
            <th className="num">On hand</th>
            <th className="num">Already used</th>
            <th>Opened</th>
          </tr>
        </thead>
        <tbody>
          {items.map((c) => (
            <tr key={c.id}>
              <td>
                <Link to={`/containments/${c.id}`}>
                  <strong>{c.number}</strong>
                </Link>{" "}
                {c.title} <Sev s={c.severity} />
                {c.car_number && <div className="muted small">corrective action {c.car_number}</div>}
              </td>
              {showPart && (
                <td>
                  <Link to={`/parts/${c.part_id}`}>{c.part_number}</Link> <Badge value={c.criticality} />
                </td>
              )}
              <td>
                {c.site_code} <span className="muted small">{c.supplier}</span>
              </td>
              <td>
                <CnStatus s={c.status} />
                {c.totals.to_hold > 0 && <div className="small">{fmt.plural(c.totals.to_hold, "lot")} not held</div>}
                {c.status !== "closed" && c.totals.to_hold === 0 && c.totals.to_disposition > 0 && (
                  <div className="muted small">{c.totals.to_disposition} to disposition</div>
                )}
              </td>
              <td className="num">{c.totals.lots}</td>
              <td className="num">{fmt.n(c.totals.on_hand)}</td>
              <td className="num">{fmt.n(c.totals.consumed)}</td>
              <td className="small">
                {fmt.date(c.created_at)} <span className="muted">{c.created_by}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function ContainmentsPage() {
  const { user } = useUser();
  const [view, setView] = useState("active");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [adding, setAdding] = useState(false);
  const nav = useNavigate();
  const url = "/api/containments" + qs({ status: view, q, limit: PAGE, offset });
  const { data, error } = useLoad<ContainmentPage>(url, [url]);
  const c = data?.counts;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Containment</h1>
          <p>
            Suspect material from a supplier: which lots, where they are now, what holding them does to supply, and which customers may already
            have parts from them.
          </p>
        </div>
        {can(user, "analyst") && (
          <button className="primary" onClick={() => setAdding(true)}>
            + New containment
          </button>
        )}
      </div>
      <ErrorBox error={error} />
      <div className="filters">
        <SearchBox
          value={q}
          onChange={(v) => {
            setQ(v);
            setOffset(0);
          }}
          placeholder="Search number, part, site, lot…"
          label="Search containments"
        />
        <Chips
          value={view}
          onChange={(v) => {
            setView(v || "active");
            setOffset(0);
          }}
          options={[
            { value: "active", label: "Active", count: c?.active },
            { value: "open", label: "Not yet held", count: c?.open, tone: "red" },
            { value: "contained", label: "Contained", count: c?.contained },
            { value: "closed", label: "Closed", count: c?.closed },
            { value: "all", label: "All" },
          ]}
        />
      </div>
      <Card>
        {data ? (
          <>
            <ContainmentTable items={data.items} />
            <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
          </>
        ) : (
          <Skeleton />
        )}
      </Card>
      {adding && <NewContainmentModal onClose={() => setAdding(false)} onDone={(id) => nav(`/containments/${id}`)} />}
    </>
  );
}

export function NewContainmentModal({ onClose, onDone, partId }: { onClose: () => void; onDone: (id: number) => void; partId?: number }) {
  const { meta, user, refresh } = useUser();
  const toast = useToast();
  const [f, setF] = useState({
    part_id: String(partId ?? ""),
    site_id: "",
    title: "",
    defect: "",
    severity: "major",
    owner: user!.username,
    mode: "lots" as "lots" | "range",
    received_from: "",
    received_to: meta.today as string,
    hold: true,
  });
  const [picked, setPicked] = useState<string[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const rurl = f.part_id && f.site_id ? `/api/containments/receipts?part_id=${f.part_id}&site_id=${f.site_id}` : null;
  const { data: receipts } = useLoad<Any[]>(rurl, [rurl]);
  useEffect(() => setPicked([]), [rurl]);
  const set = (k: string, v: Any) => setF({ ...f, [k]: v });
  const ready = f.part_id && f.site_id && f.title.trim().length >= 5 && (f.mode === "lots" ? picked.length > 0 : f.received_from && f.received_to);
  const save = () => {
    setBusy(true);
    api
      .post<Any>("/api/containments", {
        title: f.title,
        part_id: Number(f.part_id),
        site_id: Number(f.site_id),
        defect: f.defect,
        severity: f.severity,
        owner: f.owner,
        hold: f.hold,
        lot_numbers: f.mode === "lots" ? picked : [],
        received_from: f.mode === "range" ? f.received_from : null,
        received_to: f.mode === "range" ? f.received_to : null,
      })
      .then((r) => {
        toast("ok", `${r.number} opened${f.hold ? " and suspect stock held" : ""}.`);
        refresh();
        onDone(r.id);
      })
      .catch((e) => setErr(e.message))
      .finally(() => setBusy(false));
  };
  return (
    <Modal
      title="New containment"
      width={640}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!ready || busy} onClick={save}>
            {f.hold ? "Open and hold suspect stock" : "Open containment"}
          </button>
        </>
      }
    >
      <div className="form-row">
        <Field label="Part">
          <select value={f.part_id} onChange={(e) => set("part_id", e.target.value)} aria-label="Part">
            <option value="">Select…</option>
            {meta.parts.map((p: Any) => (
              <option key={p.id} value={p.id}>
                {p.part_number} — {p.description}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Supplier site">
          <select value={f.site_id} onChange={(e) => set("site_id", e.target.value)} aria-label="Supplier site">
            <option value="">Select…</option>
            {meta.sites.map((s: Any) => (
              <option key={s.id} value={s.id}>
                {s.code} — {s.supplier}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <Field label="Problem">
        <input value={f.title} onChange={(e) => set("title", e.target.value)} placeholder="e.g. Gasket leak at the sealing bead" aria-label="Problem" />
      </Field>
      <Field label="Details (optional)">
        <textarea rows={2} value={f.defect} onChange={(e) => set("defect", e.target.value)} placeholder="What was found, where, how many" />
      </Field>
      <div className="form-row">
        <Field label="Severity">
          <select value={f.severity} onChange={(e) => set("severity", e.target.value)}>
            <option value="minor">minor</option>
            <option value="major">major</option>
            <option value="critical">critical</option>
          </select>
        </Field>
        <Field label="Owner">
          <select value={f.owner} onChange={(e) => set("owner", e.target.value)}>
            {users(meta).map((u: Any) => (
              <option key={u.username} value={u.username}>
                {u.display_name}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <Field label="Suspect material">
        <Chips
          value={f.mode}
          onChange={(v) => set("mode", v || "lots")}
          options={[
            { value: "lots", label: "Pick lots" },
            { value: "range", label: "Received between" },
          ]}
        />
      </Field>
      {f.mode === "range" ? (
        <div className="form-row">
          <Field label="From">
            <input type="date" value={f.received_from} onChange={(e) => set("received_from", e.target.value)} aria-label="Received from" />
          </Field>
          <Field label="To">
            <input type="date" value={f.received_to} onChange={(e) => set("received_to", e.target.value)} aria-label="Received to" />
          </Field>
        </div>
      ) : !rurl ? (
        <p className="muted small">Pick the part and the supplier site to see their receipts.</p>
      ) : !receipts ? (
        <Skeleton rows={2} />
      ) : receipts.length === 0 ? (
        <p className="muted small">No receipts of this part from this site.</p>
      ) : (
        <div className="lot-pick">
          {receipts.map((r) => (
            <label key={r.receipt_number} className={`lot-chip ${picked.includes(r.lot_number) ? "on" : ""}`}>
              <input
                type="checkbox"
                disabled={!r.lot_number}
                checked={picked.includes(r.lot_number)}
                onChange={(e) => setPicked(e.target.checked ? [...picked, r.lot_number] : picked.filter((x) => x !== r.lot_number))}
              />
              <strong>{r.lot_number ?? r.receipt_number}</strong> <span className="muted small">{fmt.date(r.received_date)} · {fmt.n(r.qty)}</span>
            </label>
          ))}
        </div>
      )}
      <label className="check">
        <input type="checkbox" checked={f.hold} onChange={(e) => set("hold", e.target.checked)} /> Hold suspect stock on hand now (takes it out of
        usable stock in every projection)
      </label>
      <ErrorBox error={err} />
    </Modal>
  );
}

// ============================================================================ containment detail

export function ContainmentDetail() {
  const { id } = useParams();
  const { user, refresh } = useUser();
  const toast = useToast();
  const nav = useNavigate();
  const { data: c, error, setData } = useLoad<Any>(`/api/containments/${id}`, [id]);
  const [disp, setDisp] = useState<Any | null>(null);
  const [closing, setClosing] = useState(false);
  const [scar, setScar] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const edit = can(user, "analyst") && c?.status !== "closed";
  const done = (r: Any, msg?: string) => {
    setData(r);
    refresh();
    if (msg) toast("ok", msg);
  };
  if (error) return <ErrorBox error={error} />;
  if (!c) return <Skeleton rows={8} />;
  const t = c.totals;
  const hold = () =>
    api
      .post<Any>(`/api/containments/${c.id}/hold`, {})
      .then((r) => done(r, `${fmt.plural(r.held_now.length, "lot")} held.`))
      .catch((e) => setErr(e.message));
  return (
    <>
      <div className="muted small crumbs">
        <Link to="/containments">Containment</Link> / {c.number}
      </div>
      <div className="page-head">
        <div>
          <h1>
            {c.number} — {c.title} <Sev s={c.severity} /> <CnStatus s={c.status} />
          </h1>
          <p>
            <Link to={`/parts/${c.part_id}`}>{c.part_number}</Link> {c.part_description} from{" "}
            <Link to={`/suppliers/${c.supplier_id}`}>
              {c.site_code} ({c.supplier})
            </Link>
            . Scope: {c.lot_numbers.length > 0 && <>lots {c.lot_numbers.join(", ")}</>}
            {c.lot_numbers.length > 0 && c.received_from && " and "}
            {c.received_from && (
              <>
                received {fmt.date(c.received_from)} – {fmt.date(c.received_to)}
              </>
            )}
            . Owner {c.owner}.
          </p>
          {c.defect && <p className="small">{c.defect}</p>}
        </div>
        <div className="head-actions">
          {c.car_id ? (
            <Link className="btn" to={`/corrective-actions/${c.car_id}`}>
              Corrective action {c.car_number} →
            </Link>
          ) : (
            can(user, "analyst") && <button onClick={() => setScar(true)}>Raise corrective action (SCAR)</button>
          )}
          {edit && t.to_disposition === 0 && (
            <button className="primary" onClick={() => setClosing(true)}>
              Close containment
            </button>
          )}
        </div>
      </div>
      <ErrorBox error={err} />
      <div className="stats">
        <Stat label="Suspect lots" value={t.lots} sub={`${fmt.n(t.received)} received`} />
        <Stat label="On hand" value={fmt.n(t.on_hand)} sub={t.estimated ? "partly estimated (FIFO)" : "from lot records"} tone={t.to_hold ? "red" : ""} />
        <Stat label="Held" value={fmt.n(t.held)} sub={t.to_hold ? `${fmt.plural(t.to_hold, "lot")} not held yet` : "nothing left to hold"} tone={t.to_hold ? "red" : "green"} />
        <Stat label="Already used" value={fmt.n(t.consumed)} sub="built into products" tone={t.consumed ? "amber" : ""} />
        <Stat label="Rejected / good" value={`${fmt.n(t.rejected)} / ${fmt.n(t.good)}`} sub={`${fmt.plural(t.to_disposition, "lot")} to disposition`} />
      </div>
      {c.status === "closed" && (
        <Card title="Closed">
          <p className="small">
            Closed by {c.closed_by} {fmt.dt(c.closed_at)}. {c.close_note}
            {c.customer_decision && (
              <>
                {" "}
                Customers: <Badge value={c.customer_decision === "notified" ? "notified" : "not required"} tone="blue" />
              </>
            )}
          </p>
        </Card>
      )}
      {c.impact.length > 0 && (
        <Card
          title={
            <>
              What holding it does to supply{" "}
              <Help text="28-day projection at each plant without this containment, compared with all of its suspect stock held. Holding takes the stock out of usable stock everywhere: part pages, the Daily Exceptions queue and scenarios." />
            </>
          }
          actions={
            edit &&
            t.to_hold > 0 && (
              <button className="primary" onClick={hold}>
                Hold {fmt.n(c.impact.reduce((s: number, x: Any) => s + x.pending_hold_qty, 0))} suspect units
              </button>
            )
          }
        >
          {c.impact.map((x: Any) => (
            <div key={x.plant_id} className="impact-row">
              <p>
                <strong>{x.plant_code}</strong>: {x.held_qty > 0 && <>{fmt.n(x.held_qty)} held</>}
                {x.held_qty > 0 && x.pending_hold_qty > 0 && " + "}
                {x.pending_hold_qty > 0 && <>{fmt.n(x.pending_hold_qty)} still to hold</>}. First shortage{" "}
                <strong>{x.first_shortage_without ? fmt.date(x.first_shortage_without) : "none in 28 days"}</strong> without it →{" "}
                <strong className={x.first_shortage_with !== x.first_shortage_without ? "text-red" : ""}>
                  {x.first_shortage_with ? fmt.date(x.first_shortage_with) : "none in 28 days"}
                </strong>{" "}
                with it held. {x.extra_short > 0 ? <>{fmt.n(x.extra_short)} more units short at the worst point.</> : "No extra shortage."}
              </p>
              {x.extra_short > 0 && <CustomersCard d={x.downstream as Downstream} title={`Customers short because of the hold at ${x.plant_code}`} />}
            </div>
          ))}
        </Card>
      )}
      <Card title="Suspect lots">
        <div className="table-wrap">
          <table className="dense">
            <thead>
              <tr>
                <th>Lot</th>
                <th>Plant</th>
                <th>Received</th>
                <th className="num">Qty</th>
                <th className="num">
                  On hand <Help text="From a lot record when there is one. Otherwise estimated first-in-first-out: the plant's usable stock is assumed to be the most recently received material." />
                </th>
                <th className="num">Used</th>
                <th>State</th>
                <th>Disposition</th>
                {edit && <th />}
              </tr>
            </thead>
            <tbody>
              {c.lots.map((x: Any) => (
                <tr key={x.id}>
                  <td>
                    <strong>{x.lot_number}</strong>
                  </td>
                  <td>{x.plant_code}</td>
                  <td>{fmt.date(x.received_date)}</td>
                  <td className="num">{fmt.n(x.received_qty)}</td>
                  <td className="num">
                    {fmt.n(x.on_hand_qty)} {x.on_hand_qty > 0 && <span className="muted small">{x.on_hand_basis === "estimate" ? "est." : "lot record"}</span>}
                  </td>
                  <td className="num">{fmt.n(x.consumed_qty)}</td>
                  <td>
                    <Badge value={DISP_LABEL[x.state] ?? x.state} tone={STATE_TONE[x.state] ?? "gray"} />
                  </td>
                  <td className="small">
                    {x.disposition ? (
                      <>
                        {x.good_qty > 0 && <>{fmt.n(x.good_qty)} good </>}
                        {x.rejected_qty > 0 && <>{fmt.n(x.rejected_qty)} rejected </>}
                        <span className="muted">
                          {x.dispositioned_by} {fmt.date(x.dispositioned_on)}
                        </span>
                        {x.note && <div className="muted">{x.note}</div>}
                      </>
                    ) : (
                      "—"
                    )}
                  </td>
                  {edit && (
                    <td>
                      {!x.disposition && x.on_hand_qty > 0 && (
                        <button className="small-btn" onClick={() => setDisp(x)}>
                          Disposition
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <CustomersCard
        d={c.trace as Downstream}
        title={`Already built: ${fmt.n(c.trace.consumed_qty)} suspect units used since ${fmt.date(c.trace.built_from)}`}
        empty="None of the suspect material has been used yet."
        cols={{ units: "Units that may contain it", revenue: "Value of those units", from: "Built from" }}
      />
      <p className="muted small">{c.trace.basis}</p>
      {disp && <DispositionModal c={c} lot={disp} onClose={() => setDisp(null)} onDone={(r) => (setDisp(null), done(r, `Lot ${disp.lot_number} dispositioned.`))} />}
      {closing && <CloseContainmentModal c={c} onClose={() => setClosing(false)} onDone={(r) => (setClosing(false), done(r, `${c.number} closed.`))} />}
      {scar && <ScarFromContainmentModal c={c} onClose={() => setScar(false)} onDone={(car) => nav(`/corrective-actions/${car.id}`)} />}
    </>
  );
}

function DispositionModal({ c, lot, onClose, onDone }: { c: Any; lot: Any; onClose: () => void; onDone: (r: Any) => void }) {
  const { user } = useUser();
  const [kind, setKind] = useState("sort");
  const [good, setGood] = useState(String(lot.on_hand_qty));
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const q = lot.on_hand_qty;
  const rejected = Math.max(q - Number(good || 0), 0);
  const deviation = kind === "use_as_is";
  const ok = !(deviation && (!can(user, "approver") || note.trim().length < 10)) && !(kind === "sort" && (Number(good) < 0 || Number(good) > q));
  const save = () =>
    api
      .post<Any>(`/api/containments/${c.id}/lots/${lot.id}/disposition`, {
        disposition: kind,
        good_qty: kind === "sort" ? Number(good) : null,
        rejected_qty: kind === "sort" ? rejected : null,
        note,
      })
      .then(onDone)
      .catch((e) => setErr(e.message));
  return (
    <Modal
      title={`Disposition lot ${lot.lot_number} (${fmt.n(q)} on hand)`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!ok} onClick={save}>
            Save disposition
          </button>
        </>
      }
    >
      <Field label="Decision">
        <Chips value={kind} onChange={(v) => setKind(v || "sort")} options={Object.entries(DISP_LABEL).map(([value, label]) => ({ value, label }))} />
      </Field>
      {kind === "sort" && (
        <div className="form-row">
          <Field label="Good after sorting">
            <input type="number" min={0} max={q} value={good} onChange={(e) => setGood(e.target.value)} aria-label="Good quantity" />
          </Field>
          <Field label="Rejected">
            <input value={fmt.n(rejected)} readOnly aria-label="Rejected quantity" />
          </Field>
        </div>
      )}
      <p className="muted small">
        {kind === "sort" && "Good units go back to usable stock; rejected units stay out."}
        {kind === "scrap" && "All of it stays out of usable stock."}
        {kind === "return" && "All of it goes back to the supplier and stays out of usable stock."}
        {deviation && "All of it goes back to usable stock. This is a deviation: an approver must record why it is acceptable."}
      </p>
      {deviation && !can(user, "approver") && <div className="error-box">Only an approver can accept suspect material as is.</div>}
      <Field label={deviation ? "Reason (required)" : "Note"}>
        <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} aria-label="Disposition note" />
      </Field>
      <ErrorBox error={err} />
    </Modal>
  );
}

function CloseContainmentModal({ c, onClose, onDone }: { c: Any; onClose: () => void; onDone: (r: Any) => void }) {
  const [note, setNote] = useState("");
  const [decision, setDecision] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const escaped = c.totals.consumed > 0;
  const save = () =>
    api
      .post<Any>(`/api/containments/${c.id}/close`, { note, customer_decision: decision || null })
      .then(onDone)
      .catch((e) => setErr(e.message));
  return (
    <Modal
      title={`Close ${c.number}`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={note.trim().length < 10 || (escaped && !decision)} onClick={save}>
            Close containment
          </button>
        </>
      }
    >
      <Field label="How it was resolved">
        <textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} aria-label="Resolution" />
      </Field>
      {escaped && (
        <Field label={`${fmt.n(c.totals.consumed)} suspect units were already used. Customers:`}>
          <Chips
            value={decision}
            onChange={setDecision}
            options={[
              { value: "notified", label: "Notified" },
              { value: "not_required", label: "Notification not required" },
            ]}
          />
        </Field>
      )}
      <ErrorBox error={err} />
    </Modal>
  );
}

function ScarFromContainmentModal({ c, onClose, onDone }: { c: Any; onClose: () => void; onDone: (car: Any) => void }) {
  const { meta, user, refresh } = useUser();
  const [owner, setOwner] = useState(user!.username);
  const [contact, setContact] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const save = () =>
    api
      .post<Any>(`/api/containments/${c.id}/scar`, { owner, supplier_contact: contact })
      .then((r) => {
        refresh();
        onDone(r);
      })
      .catch((e) => setErr(e.message));
  return (
    <Modal
      title={`Corrective action request to ${c.site_code}`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" onClick={save}>
            Issue SCAR
          </button>
        </>
      }
    >
      <p className="small">
        The problem, severity and suspect lots are copied from {c.number}. The supplier must confirm containment within{" "}
        {c.severity === "critical" ? "1 day" : "2 days"}, give a root cause within 14 days and implement within 30.
      </p>
      <div className="form-row">
        <Field label="Owner">
          <select value={owner} onChange={(e) => setOwner(e.target.value)}>
            {users(meta).map((u: Any) => (
              <option key={u.username} value={u.username}>
                {u.display_name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Supplier contact">
          <input value={contact} onChange={(e) => setContact(e.target.value)} placeholder="e.g. Plant quality manager" />
        </Field>
      </div>
      <ErrorBox error={err} />
    </Modal>
  );
}

// ============================================================================ corrective actions

export function CarTable({ items, showSupplier = true }: { items: CarOut[]; showSupplier?: boolean }) {
  if (!items.length) return <Empty icon="✓" title="No corrective actions here" />;
  return (
    <div className="table-wrap">
      <table className="dense">
        <thead>
          <tr>
            <th>Corrective action</th>
            {showSupplier && <th>Supplier site</th>}
            <th>Stage</th>
            <th>Stage due</th>
            <th>Owner</th>
            <th>Issued</th>
          </tr>
        </thead>
        <tbody>
          {items.map((c) => (
            <tr key={c.id} className={c.overdue ? "row-late" : ""}>
              <td>
                <Link to={`/corrective-actions/${c.id}`}>
                  <strong>{c.number}</strong>
                </Link>{" "}
                {c.title} <Sev s={c.severity} />
                <div className="muted small">
                  {c.part_number}
                  {c.containment_number && <> · from {c.containment_number}</>}
                  {c.rejections > 0 && <> · {fmt.plural(c.rejections, "response")} rejected</>}
                </div>
              </td>
              {showSupplier && (
                <td>
                  {c.site_code} <span className="muted small">{c.supplier}</span>
                </td>
              )}
              <td>
                <StageBadge c={c} />
              </td>
              <td style={{ whiteSpace: "nowrap" }}>
                <DueText c={c} />
              </td>
              <td>{c.owner}</td>
              <td className="small">
                {fmt.date(c.issued_on)} <span className="muted">{c.age_days} d ago</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function CarsPage() {
  const { user } = useUser();
  const [view, setView] = useState("open");
  const [q, setQ] = useState(new URLSearchParams(location.search).get("q") ?? "");
  const [offset, setOffset] = useState(0);
  const [adding, setAdding] = useState(false);
  const nav = useNavigate();
  const url = "/api/cars" + qs({ status: view, q, limit: PAGE, offset });
  const { data, error } = useLoad<CarPage>(url, [url]);
  const c = data?.counts;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Corrective actions</h1>
          <p>
            Supplier corrective action requests (8D): containment, root cause, the fix, and proof from receiving inspection that it worked. Each open
            stage is also a Supplier Action for its owner.
          </p>
        </div>
        {can(user, "analyst") && (
          <button className="primary" onClick={() => setAdding(true)}>
            + New corrective action
          </button>
        )}
      </div>
      <ErrorBox error={error} />
      <div className="filters">
        <SearchBox
          value={q}
          onChange={(v) => {
            setQ(v);
            setOffset(0);
          }}
          placeholder="Search number, problem, supplier…"
          label="Search corrective actions"
        />
        <Chips
          value={view}
          onChange={(v) => {
            setView(v || "open");
            setOffset(0);
          }}
          options={[
            { value: "open", label: "Open", count: c?.open },
            { value: "overdue", label: "Overdue", count: c?.overdue, tone: "red" },
            { value: "closed", label: "Closed", count: c?.closed },
            { value: "all", label: "All" },
          ]}
        />
      </div>
      {c && c.open > 0 && (
        <div className="stage-strip">
          {(["containment", "root_cause", "implementation", "verification"] as const).map((s) => (
            <div key={s}>
              <strong>{c[s] ?? 0}</strong>
              <span className="muted small">{STAGE_SHORT[s]}</span>
            </div>
          ))}
        </div>
      )}
      <Card>
        {data ? (
          <>
            <CarTable items={data.items} />
            <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
          </>
        ) : (
          <Skeleton />
        )}
      </Card>
      {adding && <NewCarModal onClose={() => setAdding(false)} onDone={(id) => nav(`/corrective-actions/${id}`)} />}
    </>
  );
}

const STAGE_SHORT: Record<string, string> = {
  containment: "waiting for containment",
  root_cause: "waiting for root cause",
  implementation: "fix being implemented",
  verification: "verifying the fix",
};

export function NewCarModal({ onClose, onDone, siteId }: { onClose: () => void; onDone: (id: number) => void; siteId?: number }) {
  const { meta, user, refresh } = useUser();
  const [f, setF] = useState({ site_id: String(siteId ?? ""), part_id: "", title: "", problem: "", severity: "major", owner: user!.username, supplier_contact: "" });
  const [err, setErr] = useState<string | null>(null);
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  const save = () =>
    api
      .post<Any>("/api/cars", { ...f, site_id: Number(f.site_id), part_id: f.part_id ? Number(f.part_id) : null })
      .then((r) => {
        refresh();
        onDone(r.id);
      })
      .catch((e) => setErr(e.message));
  return (
    <Modal
      title="New corrective action request"
      width={600}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!f.site_id || f.title.trim().length < 5} onClick={save}>
            Issue SCAR
          </button>
        </>
      }
    >
      <div className="form-row">
        <Field label="Supplier site">
          <select value={f.site_id} onChange={(e) => set("site_id", e.target.value)} aria-label="Supplier site">
            <option value="">Select…</option>
            {meta.sites.map((s: Any) => (
              <option key={s.id} value={s.id}>
                {s.code} — {s.supplier}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Part (optional)">
          <select value={f.part_id} onChange={(e) => set("part_id", e.target.value)} aria-label="Part">
            <option value="">Any part from the site</option>
            {meta.parts.map((p: Any) => (
              <option key={p.id} value={p.id}>
                {p.part_number}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <Field label="Problem">
        <input value={f.title} onChange={(e) => set("title", e.target.value)} aria-label="Problem" />
      </Field>
      <Field label="Details">
        <textarea rows={3} value={f.problem} onChange={(e) => set("problem", e.target.value)} />
      </Field>
      <div className="form-row">
        <Field label="Severity">
          <select value={f.severity} onChange={(e) => set("severity", e.target.value)}>
            <option value="minor">minor</option>
            <option value="major">major</option>
            <option value="critical">critical</option>
          </select>
        </Field>
        <Field label="Owner">
          <select value={f.owner} onChange={(e) => set("owner", e.target.value)}>
            {users(meta).map((u: Any) => (
              <option key={u.username} value={u.username}>
                {u.display_name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Supplier contact">
          <input value={f.supplier_contact} onChange={(e) => set("supplier_contact", e.target.value)} />
        </Field>
      </div>
      <ErrorBox error={err} />
    </Modal>
  );
}

export function CarDetail() {
  const { id } = useParams();
  const { user, refresh, meta } = useUser();
  const toast = useToast();
  const { data: c, error, setData } = useLoad<Any>(`/api/cars/${id}`, [id]);
  const [form, setForm] = useState<Any>({});
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  useEffect(() => {
    setForm({ implemented_on: meta.today });
    setNote("");
    setErr(null);
  }, [c?.stage, c?.rejections, meta.today]);
  if (error) return <ErrorBox error={error} />;
  if (!c) return <Skeleton rows={8} />;
  const edit = can(user, "analyst");
  const open = ["containment", "root_cause", "implementation", "verification"].includes(c.stage);
  const post = (path: string, body: Any, msg: string) =>
    api
      .post<Any>(`/api/cars/${c.id}/${path}`, body)
      .then((r) => {
        setData(r);
        refresh();
        toast("ok", msg);
      })
      .catch((e) => setErr(e.message));
  const f = (k: string) => form[k] ?? "";
  const setf = (k: string) => (e: Any) => setForm({ ...form, [k]: e.target.value });
  const ev = c.effectiveness;
  return (
    <>
      <div className="muted small crumbs">
        <Link to="/corrective-actions">Corrective actions</Link> / {c.number}
      </div>
      <div className="page-head">
        <div>
          <h1>
            {c.number} — {c.title} <Sev s={c.severity} /> <StageBadge c={c} />
          </h1>
          <p>
            To <Link to={`/suppliers/${c.supplier_id}`}>{c.site_code} ({c.supplier})</Link>
            {c.supplier_contact && <>, {c.supplier_contact}</>}
            {c.part_number && (
              <>
                {" "}
                for <Link to={`/parts/${c.part_id}`}>{c.part_number}</Link>
              </>
            )}
            . Issued {fmt.date(c.issued_on)} by {c.created_by}; owner {c.owner}.
            {c.containment_id && (
              <>
                {" "}
                From <Link to={`/containments/${c.containment_id}`}>{c.containment_number}</Link>.
              </>
            )}
          </p>
          {c.problem && <p className="small pre">{c.problem}</p>}
        </div>
        {open && can(user, "approver") && <button onClick={() => setCancelling(true)}>Cancel</button>}
      </div>
      <ol className="stepper">
        {c.steps.map((s: Any, i: number) => (
          <li key={s.stage} className={`step ${s.state}`}>
            <span className="num">{s.state === "done" ? "✓" : i + 1}</span>
            <div>
              {s.label}
              {s.state === "current" && (
                <div className="small">
                  <DueText c={c} />
                </div>
              )}
            </div>
          </li>
        ))}
      </ol>
      <ErrorBox error={err} />
      <div className="grid2">
        <Card title="Supplier responses">
          <dl className="answers">
            <dt>Containment</dt>
            <dd>{c.containment_response || <span className="muted">—</span>}</dd>
            <dt>Root cause</dt>
            <dd>{c.root_cause || <span className="muted">—</span>}</dd>
            <dt>Corrective action</dt>
            <dd>{c.corrective_action || <span className="muted">—</span>}</dd>
            <dt>Preventive action</dt>
            <dd>{c.preventive_action || <span className="muted">—</span>}</dd>
            <dt>Implemented</dt>
            <dd>{c.implemented_on ? fmt.date(c.implemented_on) : <span className="muted">—</span>}</dd>
          </dl>
          {c.stage === "closed" && (
            <p className="small">
              <Badge value="effective" tone="green" /> Closed by {c.closed_by} {fmt.dt(c.closed_at)}. {c.close_note}
            </p>
          )}
          {c.stage === "cancelled" && <p className="small">Cancelled by {c.closed_by}: {c.close_note}</p>}
        </Card>
        {edit && ["containment", "root_cause", "implementation"].includes(c.stage) && (
          <Card title={`Record the supplier's response: ${c.stage_label}`}>
            {c.stage === "containment" && (
              <Field label="What the supplier did to contain it">
                <textarea rows={3} value={f("containment_response")} onChange={setf("containment_response")} aria-label="Containment response" />
              </Field>
            )}
            {c.stage === "root_cause" && (
              <>
                <Field label="Root cause">
                  <textarea rows={3} value={f("root_cause")} onChange={setf("root_cause")} aria-label="Root cause" />
                </Field>
                <Field label="Corrective action">
                  <textarea rows={2} value={f("corrective_action")} onChange={setf("corrective_action")} aria-label="Corrective action" />
                </Field>
              </>
            )}
            {c.stage === "implementation" && (
              <>
                <Field label="Implemented on">
                  <input type="date" value={f("implemented_on")} onChange={setf("implemented_on")} aria-label="Implemented on" />
                </Field>
                <Field label="Preventive action (other lines, other parts)">
                  <textarea rows={2} value={f("preventive_action")} onChange={setf("preventive_action")} aria-label="Preventive action" />
                </Field>
              </>
            )}
            <Field label="Your note (required to reject)">
              <input value={note} onChange={(e) => setNote(e.target.value)} aria-label="Review note" />
            </Field>
            <div className="btn-row">
              <button className="primary" onClick={() => post("respond", { accept: true, note, ...form }, "Response accepted.")}>
                Accept and move on
              </button>
              <button disabled={note.trim().length < 10} onClick={() => post("respond", { accept: false, note, ...form }, "Response rejected: 7 more days.")}>
                Reject response
              </button>
            </div>
          </Card>
        )}
        {(c.stage === "verification" || c.stage === "closed") && (
          <Card title={<>Did the fix work? <Help text={ev.rule} /></>}>
            <div className="stats">
              <Stat label={`DPM before (from ${fmt.date(ev.before_from)})`} value={fmt.n(ev.before.dpm)} sub={`${fmt.n(ev.before.defective)} / ${fmt.n(ev.before.inspected)} inspected`} />
              <Stat
                label="DPM since the fix"
                value={fmt.n(ev.after.dpm)}
                sub={`${fmt.n(ev.after.defective)} / ${fmt.n(ev.after.inspected)} inspected, ${fmt.plural(ev.after.inspected_receipts, "receipt")}`}
                tone={ev.verdict === "effective" ? "green" : ev.verdict === "not_effective" ? "red" : "amber"}
              />
            </div>
            <p>
              <Badge value={ev.verdict.replace(/_/g, " ")} tone={ev.verdict === "effective" ? "green" : ev.verdict === "not_effective" ? "red" : "amber"} /> {ev.why}
            </p>
            {edit && c.stage === "verification" && (
              <>
                <Field label={ev.verdict === "effective" ? "Note (optional)" : "Reason (required)"}>
                  <input value={note} onChange={(e) => setNote(e.target.value)} aria-label="Verification note" />
                </Field>
                <div className="btn-row">
                  <button
                    className="primary"
                    disabled={ev.verdict !== "effective" && (!can(user, "approver") || note.trim().length < 10)}
                    title={ev.verdict !== "effective" ? "Against the data: approver only, with a reason" : ""}
                    onClick={() => post("verify", { effective: true, note }, `${c.number} closed.`)}
                  >
                    Effective: close it
                  </button>
                  <button disabled={note.trim().length < 10} onClick={() => post("verify", { effective: false, note }, "Sent back for a new root cause.")}>
                    Not effective: back to root cause
                  </button>
                </div>
                {ev.verdict !== "effective" && !can(user, "approver") && (
                  <p className="muted small">Closing it as effective against the data needs an approver.</p>
                )}
              </>
            )}
          </Card>
        )}
      </div>
      <Card title="History">
        <ul className="timeline">
          {c.events.map((e: Any, i: number) => (
            <li key={i}>
              <span className="muted small">{fmt.dt(e.at)}</span> <Badge value={e.kind} tone={e.kind === "rejected" || e.kind === "reopened" ? "red" : e.kind === "verified" ? "green" : "blue"} />{" "}
              <span className="small">{e.stage_label}</span> — {e.username}
              {e.note && <div className="small">{e.note}</div>}
            </li>
          ))}
        </ul>
      </Card>
      {cancelling && (
        <Modal
          title={`Cancel ${c.number}`}
          onClose={() => setCancelling(false)}
          footer={
            <>
              <button onClick={() => setCancelling(false)}>Back</button>
              <button className="primary" disabled={note.trim().length < 10} onClick={() => (setCancelling(false), post("cancel", { note }, `${c.number} cancelled.`))}>
                Cancel corrective action
              </button>
            </>
          }
        >
          <Field label="Why">
            <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
        </Modal>
      )}
    </>
  );
}

// ============================================================================ cards on other pages

export function SupplierQualityCard({ cars, containments, siteId }: { cars: CarOut[]; containments: ContainmentOut[]; siteId?: number }) {
  const { user } = useUser();
  const nav = useNavigate();
  const [adding, setAdding] = useState(false);
  return (
    <Card
      title="Quality: corrective actions and containment"
      actions={
        can(user, "analyst") && (
          <button className="small-btn" onClick={() => setAdding(true)}>
            + Corrective action
          </button>
        )
      }
    >
      {cars.length === 0 && containments.length === 0 ? (
        <p className="muted small">No corrective actions or containments for this supplier.</p>
      ) : (
        <>
          {cars.length > 0 && <CarTable items={cars} showSupplier={false} />}
          {containments.length > 0 && (
            <>
              <h4 className="sub-h">Containments</h4>
              <ContainmentTable items={containments} />
            </>
          )}
        </>
      )}
      {adding && <NewCarModal siteId={siteId} onClose={() => setAdding(false)} onDone={(id) => nav(`/corrective-actions/${id}`)} />}
    </Card>
  );
}

export function PartContainmentsCard({ items, partId }: { items: ContainmentOut[]; partId: number }) {
  const { user } = useUser();
  const nav = useNavigate();
  const [adding, setAdding] = useState(false);
  return (
    <Card
      title="Containment"
      actions={
        can(user, "analyst") && (
          <button className="small-btn" onClick={() => setAdding(true)}>
            + Contain suspect lots
          </button>
        )
      }
    >
      {items.length === 0 ? (
        <p className="muted small">No open containment for this part at this plant.</p>
      ) : (
        <ContainmentTable items={items} showPart={false} />
      )}
      {adding && <NewContainmentModal partId={partId} onClose={() => setAdding(false)} onDone={(id) => nav(`/containments/${id}`)} />}
    </Card>
  );
}
