import { useState } from "react";
import { api, fmt, qs } from "../api";
import { Card, ErrorBox, Field, useLoad } from "../components";
import { can, useUser } from "../ctx";
import type { DecisionPage } from "../types";
import { Chips, Modal, Pager, SearchBox, Skeleton, useToast } from "../ui";
import { DecisionTable } from "./Incidents";
import { SavedViews, useParam } from "../team";

type Action = { key: string; label: string; title: string; prompt: string; required: boolean; primary?: boolean; danger?: boolean; done: string };

const ACTIONS: Record<string, Action> = {
  approve: { key: "approve", label: "Approve", title: "Approve decision", prompt: "Approval note (required if the capacity pool's allocation data is incomplete)", required: false, primary: true, done: "approved" },
  reject: { key: "reject", label: "Reject", title: "Reject decision", prompt: "Why is it rejected?", required: true, danger: true, done: "rejected" },
  complete: { key: "complete", label: "Mark done", title: "Mark the action done", prompt: "What was done? (e.g. PO number, supplier confirmation)", required: true, primary: true, done: "marked done" },
  verify: { key: "verify", label: "Verify closure", title: "Verify closure", prompt: "How was closure verified? (e.g. receipt inspected, shortage cleared)", required: true, primary: true, done: "closure verified" },
};

export function DecisionActions({ d, onChange }: { d: any; onChange: () => void }) {
  const { user } = useUser();
  const [open, setOpen] = useState<Action | null>(null);
  const approver = can(user, "approver");
  const analyst = can(user, "analyst");
  const available: Action[] =
    d.status === "proposed" && approver ? [ACTIONS.approve, ACTIONS.reject] : d.status === "approved" && analyst ? [ACTIONS.complete] : d.status === "completed" && approver ? [ACTIONS.verify] : [];
  const waiting = d.status === "proposed" ? "Awaiting approver" : d.status === "completed" ? "Awaiting closure check" : d.status === "approved" ? "Owner to complete" : "";
  return (
    <div style={{ minWidth: 150 }}>
      {available.map((a) => (
        <button key={a.key} className={a.primary ? "primary" : a.danger ? "danger" : ""} onClick={() => setOpen(a)}>
          {a.label}
        </button>
      ))}
      {available.length === 0 && waiting && <span className="muted small">{waiting}</span>}
      {open && <ActionModal d={d} a={open} onClose={() => setOpen(null)} onDone={onChange} />}
    </div>
  );
}

function ActionModal({ d, a, onClose, onDone }: { d: any; a: Action; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const { refresh } = useUser();
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const go = async () => {
    setErr(null);
    try {
      await api.post(`/api/decisions/${d.id}/${a.key}`, { note });
      toast("ok", `Decision #${d.id} ${a.done}.`);
      onClose();
      onDone();
      refresh();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <Modal
      title={`${a.title} #${d.id}`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className={a.danger ? "danger" : "primary"} disabled={a.required && !note.trim()} onClick={go}>
            {a.label}
          </button>
        </>
      }
    >
      <dl className="kv" style={{ marginTop: 0 }}>
        <dt>Response</dt>
        <dd>
          {d.option.replace("_", " ")} {d.site_code ? `(${d.site_code})` : d.details?.label ? `(${d.details.label})` : ""} — {d.part_number} @ {d.plant_code}
        </dd>
        <dt>Quantity / cost</dt>
        <dd>
          {fmt.n(d.allocated_qty)} units · {fmt.money(d.estimated_cost)}
        </dd>
        <dt>Owner / due</dt>
        <dd>
          {d.owner} · {fmt.date(d.due_date)}
        </dd>
        <dt>Rationale</dt>
        <dd>{d.rationale}</dd>
      </dl>
      <div style={{ marginTop: 12 }}>
        <Field label={a.prompt + (a.required ? " *" : "")}>
          <textarea autoFocus value={note} onChange={(e) => setNote(e.target.value)} aria-label="Decision note" />
        </Field>
      </div>
      <ErrorBox error={err} />
    </Modal>
  );
}

const PAGE = 25;

export default function Decisions() {
  const [status, setStatus] = useParam("status");
  const [q, setQ] = useParam("q");
  const [offset, setOffset] = useState(0);
  const url = `/api/decisions${qs({ status, q, limit: PAGE, offset })}`;
  const { data, error, reload } = useLoad<DecisionPage>(url, [url]);
  const counts = data?.counts ?? {};
  const all = Object.values(counts).reduce((a, b) => a + b, 0);
  const reset = (set: (v: string) => void) => (v: string) => {
    set(v);
    setOffset(0);
  };
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Decisions</h1>
          <p>Proposed from saved scenarios → approved by an approver → done by the owner → closure verified by an approver.</p>
        </div>
        <SavedViews page="decisions" />
      </div>
      <ErrorBox error={error} />
      <div className="filters">
        <SearchBox value={q} onChange={reset(setQ)} placeholder="Search part, owner, rationale, #id…" label="Search decisions" />
        <Chips
          value={status}
          onChange={reset(setStatus)}
          options={[
            { value: "", label: "All", count: all },
            { value: "proposed", label: "Proposed", count: counts.proposed ?? 0, tone: "red" },
            { value: "approved", label: "Approved", count: counts.approved ?? 0 },
            { value: "completed", label: "Done, to verify", count: counts.completed ?? 0, tone: "red" },
            { value: "verified", label: "Verified", count: counts.verified ?? 0 },
            { value: "rejected", label: "Rejected", count: counts.rejected ?? 0 },
          ]}
        />
      </div>
      <Card>
        {data ? (
          <>
            <DecisionTable rows={data.items} onChange={reload} />
            <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
          </>
        ) : (
          <Skeleton />
        )}
      </Card>
    </>
  );
}
