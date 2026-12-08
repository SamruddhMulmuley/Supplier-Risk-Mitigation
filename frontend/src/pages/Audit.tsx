import { useState } from "react";
import { SavedViews, useParam } from "../team";
import { api, fmt, qs } from "../api";
import { Badge, Card, ErrorBox, useLoad } from "../components";
import type { AuditPage } from "../types";
import { Empty, Help, Pager, SearchBox, Skeleton, useToast } from "../ui";

const PAGE = 50;

type Verify = { ok: boolean; checked: number; first_bad_id: number | null; reason?: string; head?: string };

export default function Audit() {
  const [q, setQ] = useParam("q");
  const [action, setAction] = useParam("action");
  const [username, setUsername] = useParam("username");
  const [offset, setOffset] = useState(0);
  const url = `/api/audit${qs({ q, action, username, limit: PAGE, offset })}`;
  const { data, error } = useLoad<AuditPage>(url, [url]);
  const filter = (set: (v: string) => void) => (v: string) => {
    set(v);
    setOffset(0);
  };
  const chain = useLoad<Verify>("/api/audit/verify");
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const v = chain.data;

  const recheck = async () => {
    setBusy(true);
    try {
      const r = await api.get<Verify>("/api/audit/verify");
      chain.reload();
      toast(r.ok ? "ok" : "error", r.ok ? `All ${r.checked} entries verified.` : `Chain broken at entry #${r.first_bad_id}.`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Audit Log</h1>
          <p>Material edits, imports, scenario runs and decisions, newest first. Entries can be added but never changed or deleted.</p>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <SavedViews page="audit" />
          {v ? (
            v.ok ? (
              <Badge tone="green" value={`✓ Chain intact · ${v.checked} entries`} title={`Latest hash ${v.head ?? ""}`} />
            ) : (
              <Badge tone="red" value={`✗ Broken at #${v.first_bad_id}`} title={v.reason} />
            )
          ) : (
            <span className="muted small">Checking chain…</span>
          )}
          <Help text="Each entry stores a SHA-256 hash of its content plus the previous entry's hash. Editing, deleting or re-ordering any entry breaks every hash after it, so tampering is detectable. The database also refuses UPDATE and DELETE on this table." />
          <button onClick={recheck} disabled={busy}>
            {busy ? "Verifying…" : "Verify now"}
          </button>
        </div>
      </div>
      <ErrorBox error={error ?? chain.error} />
      {v && !v.ok && (
        <div className="verdict bad" style={{ marginBottom: 12 }}>
          The audit chain does not verify from entry #{v.first_bad_id}: {v.reason}. Treat entries from that point on as untrusted and escalate to the system owner.
        </div>
      )}
      <div className="filters">
        <SearchBox value={q} onChange={filter(setQ)} placeholder="Search user, action, record, details…" label="Search the audit log" />
        <select value={action} onChange={(e) => filter(setAction)(e.target.value)} aria-label="Filter by action">
          <option value="">All actions</option>
          {data?.actions.map((a) => (
            <option key={a}>{a}</option>
          ))}
        </select>
        <select value={username} onChange={(e) => filter(setUsername)(e.target.value)} aria-label="Filter by user">
          <option value="">All users</option>
          {data?.users.map((u) => (
            <option key={u}>{u}</option>
          ))}
        </select>
      </div>
      <Card>
        {!data ? (
          <Skeleton />
        ) : data.items.length === 0 ? (
          <Empty title="No entries match">Try fewer words or clear the filters.</Empty>
        ) : (
          <>
          <div className="table-wrap">
          <table className="dense audit-table">
            <thead>
              <tr>
                <th>#</th>
                <th>When</th>
                <th>User</th>
                <th>Action</th>
                <th>Entity</th>
                <th>Details</th>
                <th>Hash</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((a) => (
                <tr key={a.id}>
                  <td className="muted">{a.id}</td>
                  <td style={{ whiteSpace: "nowrap" }}>{fmt.dt(a.at)}</td>
                  <td>{a.username}</td>
                  <td>{a.action}</td>
                  <td>
                    {a.entity} {a.entity_id && `#${a.entity_id}`}
                  </td>
                  <td className="small audit-details">
                    <code style={{ wordBreak: "break-all" }}>{JSON.stringify(a.details)}</code>
                  </td>
                  <td className="small muted" title={a.hash ?? ""}>
                    <code>{a.hash ? a.hash.slice(0, 10) + "…" : "—"}</code>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
          </>
        )}
      </Card>
    </>
  );
}
