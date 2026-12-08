// Integrations (Batch 12): ERP connections that import on a schedule (a database query or a folder
// of files), their run history, and API keys for other systems. Rules in backend/app/integrations.py.
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, Field, useLoad } from "../components";
import { useUser } from "../ctx";
import { Chips, Drawer, Empty, Modal, Skeleton, useToast } from "../ui";

const RUN_TONE: Record<string, string> = { ok: "green", partial: "amber", stopped: "amber", failed: "red", no_change: "gray", running: "blue" };
const RUN_LABEL: Record<string, string> = { ok: "imported", partial: "imported, rows skipped", stopped: "stopped", failed: "failed", no_change: "no change", running: "running" };

function RunBadge({ s }: { s: string }) {
  return <Badge value={RUN_LABEL[s] ?? s} tone={RUN_TONE[s] ?? "gray"} />;
}

// ------------------------------------------------------------------ connection form
function ConnectionForm({ info, conn, onClose, onSaved }: { info: any; conn: any | null; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [name, setName] = useState(conn?.name ?? "");
  const [entity, setEntity] = useState(conn?.entity ?? "po_lines");
  const [kind, setKind] = useState<"database" | "folder">(conn?.kind ?? "database");
  const [urlEnv, setUrlEnv] = useState(conn?.config.url_env ?? info.env_names[0] ?? "ERP_");
  const [query, setQuery] = useState(conn?.config.query ?? "select ... as po_number, ... as line_number\nfrom ...");
  const [folder, setFolder] = useState(conn?.config.folder ?? "erp/");
  const [pattern, setPattern] = useState(conn?.config.pattern ?? "*.csv");
  const [scheduled, setScheduled] = useState(conn ? !!conn.schedule_time : true);
  const [time, setTime] = useState(conn?.schedule_time ?? "02:00");
  const [onErrors, setOnErrors] = useState(conn?.on_errors ?? "skip_rows");
  const [enabled, setEnabled] = useState(conn?.enabled ?? true);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const config = kind === "database" ? { url_env: urlEnv, query } : { folder, pattern };
  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      if (conn) {
        await api.patch(`/api/integrations/connections/${conn.id}`, {
          name, config, on_errors: onErrors, enabled, ...(scheduled ? { schedule_time: time } : { clear_schedule: true }),
        });
      } else {
        await api.post("/api/integrations/connections", { name, entity, kind, config, on_errors: onErrors, enabled, schedule_time: scheduled ? time : null });
      }
      toast("ok", `Connection “${name}” saved`);
      onSaved();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title={conn ? `Edit ${conn.name}` : "New connection"}
      width={640}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={busy || name.trim().length < 3} onClick={save}>
            {busy ? "Saving…" : "Save connection"}
          </button>
        </>
      }
    >
      <div className="form-grid">
        <Field label="Name">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. SAP open purchase orders" />
        </Field>
        <Field label="Data it brings in" hint={conn ? "Fixed once created." : "Same columns as the import template."}>
          <select value={entity} disabled={!!conn} onChange={(e) => setEntity(e.target.value)} aria-label="Data type">
            {info.entities.map((e: string) => (
              <option key={e}>{e}</option>
            ))}
          </select>
        </Field>
      </div>
      {!conn && (
        <Chips
          value={kind}
          onChange={(v) => setKind(v as any)}
          options={[
            { value: "database", label: "ERP database (SAP, Oracle…)" },
            { value: "folder", label: "Folder of exported files" },
          ]}
        />
      )}
      {kind === "database" ? (
        <>
          <Field
            label="Database address from environment variable"
            hint={
              <>
                The address (with its password) stays in the server's environment and is never stored here. Set e.g.{" "}
                <code>ERP_SAP_URL=oracle+oracledb://user:pass@host/service</code> and restart. Found on this server:{" "}
                {info.env_names.length ? info.env_names.join(", ") : "none yet"}.
              </>
            }
          >
            <input value={urlEnv} onChange={(e) => setUrlEnv(e.target.value.toUpperCase())} list="env-names" aria-label="Environment variable" />
            <datalist id="env-names">
              {info.env_names.map((n: string) => (
                <option key={n} value={n} />
              ))}
            </datalist>
          </Field>
          <Field label="SELECT query" hint="Name each column like the import template (… as po_number). Read-only: it runs in a transaction that is always rolled back.">
            <textarea value={query} onChange={(e) => setQuery(e.target.value)} rows={6} style={{ fontFamily: "monospace", fontSize: 12 }} aria-label="Query" />
          </Field>
        </>
      ) : (
        <div className="form-grid">
          <Field label="Folder" hint={<>Inside the import folder <code>{info.import_root}</code>.</>}>
            <input value={folder} onChange={(e) => setFolder(e.target.value)} aria-label="Folder" />
          </Field>
          <Field label="File name pattern" hint="The newest matching .csv or .xlsx file is read.">
            <input value={pattern} onChange={(e) => setPattern(e.target.value)} aria-label="File pattern" />
          </Field>
        </div>
      )}
      <div className="form-grid">
        <Field label="When">
          <span className="inline-pick">
            <label>
              <input type="checkbox" checked={scheduled} onChange={(e) => setScheduled(e.target.checked)} /> Every day at
            </label>
            <input type="time" value={time} disabled={!scheduled} onChange={(e) => setTime(e.target.value)} aria-label="Time" />
          </span>
        </Field>
        <Field label="Rows with errors">
          <select value={onErrors} onChange={(e) => setOnErrors(e.target.value)} aria-label="Rows with errors">
            <option value="skip_rows">Import the valid rows, skip the rest</option>
            <option value="stop">Import nothing until the source is fixed</option>
          </select>
        </Field>
      </div>
      <label className="inline-pick">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Enabled
      </label>
      <ErrorBox error={err} />
    </Modal>
  );
}

// ------------------------------------------------------------------ run history
function RunsDrawer({ conn, onClose }: { conn: any; onClose: () => void }) {
  const { data, error } = useLoad<any[]>(`/api/integrations/connections/${conn.id}/runs`);
  return (
    <Drawer title={`Runs of ${conn.name}`} onClose={onClose}>
      <ErrorBox error={error} />
      {!data ? (
        <Skeleton rows={4} />
      ) : data.length === 0 ? (
        <Empty title="Not run yet." />
      ) : (
        <table className="dense">
          <thead>
            <tr>
              <th>When</th>
              <th>How</th>
              <th>Result</th>
              <th>What happened</th>
            </tr>
          </thead>
          <tbody>
            {data.map((r) => (
              <tr key={r.id}>
                <td className="nowrap">{fmt.dt(r.started_at)}</td>
                <td>{r.trigger === "schedule" ? "scheduled" : `by ${r.started_by}`}</td>
                <td>
                  <RunBadge s={r.status} />
                </td>
                <td className="small">
                  {r.message}
                  <div className="muted">
                    {r.source && `${r.source} · `}
                    {fmt.plural(r.rows, "row")}{r.batch_id && <> · <Link to="/imports">batch #{r.batch_id}</Link></>}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Drawer>
  );
}

// ------------------------------------------------------------------ connections tab
function Connections({ info, reload }: { info: any; reload: () => void }) {
  const toast = useToast();
  const { refresh } = useUser();
  const [editing, setEditing] = useState<any | null | undefined>(undefined);
  const [history, setHistory] = useState<any | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [tested, setTested] = useState<Record<number, any>>({});
  const run = async (c: any) => {
    setBusy(c.id);
    try {
      const r = await api.post(`/api/integrations/connections/${c.id}/run`);
      const tone = r.run.status === "failed" ? "error" : r.run.status === "ok" || r.run.status === "partial" ? "ok" : "info";
      toast(tone as any, `${c.name}: ${r.run.message}${r.exceptions ? ` Exceptions: ${r.exceptions.new} new, ${r.exceptions.worsened} worse.` : ""}`);
      reload();
      refresh();
    } catch (e: any) {
      toast("error", e.message);
    } finally {
      setBusy(null);
    }
  };
  const test = async (c: any) => {
    setBusy(c.id);
    try {
      setTested({ ...tested, [c.id]: await api.post(`/api/integrations/connections/${c.id}/test`) });
    } catch (e: any) {
      toast("error", e.message);
    } finally {
      setBusy(null);
    }
  };
  return (
    <>
      <div className="row-actions" style={{ justifyContent: "space-between", marginBottom: 12 }}>
        <p className="muted small" style={{ margin: 0 }}>
          Scheduled connections run once a day at their time, through the same checks as a manual import, then the exceptions queue refreshes.{" "}
          {info.scheduler === "in-process" ? "This server runs them itself." : <>Run <code>make imports</code> from cron every 15 minutes, or start the API with <code>RUN_SCHEDULER=1</code>.</>}
        </p>
        {info.can_manage && (
          <button className="primary" onClick={() => setEditing(null)}>
            New connection
          </button>
        )}
      </div>
      {info.connections.length === 0 ? (
        <Empty icon="⇄" title="No connections yet.">
          {info.can_manage ? "Add one to import from the ERP without uploading files." : "An approver can add one."}
        </Empty>
      ) : (
        <div className="conn-list">
          {info.connections.map((c: any) => {
            const t = tested[c.id];
            return (
              <div className="conn" key={c.id}>
                <div className="conn-head">
                  <div>
                    <h3>
                      {c.name} <Badge value={c.kind === "database" ? "ERP database" : "folder"} tone="blue" /> {!c.enabled && <Badge value="disabled" tone="gray" />}
                    </h3>
                    <div className="conn-meta">
                      <span>
                        Brings in <strong>{c.entity}</strong>
                      </span>
                      <span>{c.schedule_time ? <>Every day at <strong>{c.schedule_time}</strong>{c.todays_run_waiting ? <> · today's run is waiting for the scheduler</> : c.next_run && <> · next {fmt.date(c.next_run.slice(0, 10))} {c.next_run.slice(11, 16)}</>}</> : "Run by hand"}</span>
                      <span>{c.on_errors === "stop" ? "Stops on any row error" : "Skips rows with errors"}</span>
                    </div>
                  </div>
                  <div className="row-actions">
                    {info.can_run && (
                      <button className="primary" disabled={busy === c.id || !c.enabled} onClick={() => run(c)}>
                        {busy === c.id ? "Working…" : "Run now"}
                      </button>
                    )}
                    {info.can_manage && (
                      <>
                        <button disabled={busy === c.id} onClick={() => test(c)}>
                          Test
                        </button>
                        <button onClick={() => setEditing(c)}>Edit</button>
                      </>
                    )}
                    <button onClick={() => setHistory(c)}>History</button>
                  </div>
                </div>
                {c.kind === "database" ? (
                  <>
                    <div className="small">
                      Address from <code>{c.config.url_env}</code> {!c.env_set && <Badge value="not set on this server" tone="red" />}
                    </div>
                    <pre className="query">{c.config.query}</pre>
                  </>
                ) : (
                  <div className="small">
                    Newest <code>{c.config.pattern}</code> in <code>{c.config.folder}</code>
                  </div>
                )}
                {c.last_run && (
                  <div className="run-msg">
                    Last run {fmt.dt(c.last_run.started_at)} ({c.last_run.trigger === "schedule" ? "scheduled" : `by ${c.last_run.started_by}`}):{" "}
                    <RunBadge s={c.last_run.status} /> {c.last_run.message}
                  </div>
                )}
                {t && (
                  <div className={t.ok ? "callout" : "error-box"} style={{ marginTop: 8 }}>
                    <strong>Test: </strong>
                    {t.message}
                    {t.counts && (
                      <span>
                        {" "}
                        If imported now: {Object.entries(t.counts).map(([k, v]) => `${v} ${k}`).join(", ")}.
                      </span>
                    )}
                    {t.unknown_columns?.length > 0 && <div className="small">Ignored columns: {t.unknown_columns.join(", ")}</div>}
                    {t.sample && <pre className="query">{t.sample.join("\n")}</pre>}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {editing !== undefined && (
        <ConnectionForm
          info={info}
          conn={editing}
          onClose={() => setEditing(undefined)}
          onSaved={() => {
            setEditing(undefined);
            reload();
          }}
        />
      )}
      {history && <RunsDrawer conn={history} onClose={() => setHistory(null)} />}
    </>
  );
}

// ------------------------------------------------------------------ API tab
const ENDPOINTS: [string, string][] = [
  ["/api/v1/summary", "Headline figures: revenue at risk, parts short, high-risk suppliers, open incidents."],
  ["/api/v1/shortages?plant=PLT-A", "Parts projected to run short in 28 days, with revenue, customers and suppliers."],
  ["/api/v1/exceptions?status=active&severity=high&limit=100&offset=0", "The Daily Exceptions queue, paged."],
  ["/api/v1/suppliers", "Suppliers with assessed risk, financial health and open actions."],
];

function ApiKeys({ manage }: { manage: boolean }) {
  const toast = useToast();
  const keys = useLoad<any[]>(manage ? "/api/integrations/api-keys" : null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [days, setDays] = useState(365);
  const [made, setMade] = useState<any | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const create = async () => {
    setErr(null);
    try {
      setMade(await api.post("/api/integrations/api-keys", { name, days }));
      setCreating(false);
      setName("");
      keys.reload();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const revoke = async (k: any) => {
    if (!window.confirm(`Revoke “${k.name}”? Systems using it stop working at once.`)) return;
    await api.post(`/api/integrations/api-keys/${k.id}/revoke`);
    toast("ok", `Key “${k.name}” revoked`);
    keys.reload();
  };
  const origin = window.location.origin;
  return (
    <>
      <Card title="Read-only API for other systems">
        <p className="small">
          Dashboards, planning tools or the ERP can pull risk data with an API key. Send it as <code>Authorization: Bearer srk_…</code> (or{" "}
          <code>X-API-Key</code>). Keys only read, expire, can be revoked, and are limited to 120 calls a minute. The full description is at{" "}
          <code>/docs</code> on the API server.
        </p>
        <table className="dense">
          <thead>
            <tr>
              <th>GET</th>
              <th>Returns</th>
            </tr>
          </thead>
          <tbody>
            {ENDPOINTS.map(([u, d]) => (
              <tr key={u}>
                <td>
                  <code>{u}</code>
                </td>
                <td>{d}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <pre className="curl">{`curl -H "Authorization: Bearer srk_your_key" ${origin}/api/v1/shortages`}</pre>
      </Card>
      {manage ? (
        <Card title="API keys" actions={<button className="primary" onClick={() => setCreating(true)}>New API key</button>}>
          <ErrorBox error={keys.error} />
          {!keys.data ? (
            <Skeleton rows={3} />
          ) : keys.data.length === 0 ? (
            <Empty title="No API keys yet." />
          ) : (
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Key starts</th>
                  <th>Created</th>
                  <th>Expires</th>
                  <th>Last used</th>
                  <th className="num">Calls</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {keys.data.map((k) => (
                  <tr key={k.id}>
                    <td>{k.name}</td>
                    <td>
                      <code>{k.prefix}…</code>
                    </td>
                    <td>
                      {fmt.date(k.created_at)} <span className="muted small">by {k.created_by}</span>
                    </td>
                    <td>{k.expires_on}</td>
                    <td>{k.last_used_at ? fmt.dt(k.last_used_at) : "never"}</td>
                    <td className="num">{k.use_count}</td>
                    <td>
                      <Badge value={k.status} tone={k.status === "active" ? "green" : "gray"} />
                    </td>
                    <td>{k.status === "active" && <button onClick={() => revoke(k)}>Revoke</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      ) : (
        <p className="muted">Approvers create and revoke API keys.</p>
      )}
      {creating && (
        <Modal
          title="New API key"
          onClose={() => setCreating(false)}
          footer={
            <>
              <button onClick={() => setCreating(false)}>Cancel</button>
              <button className="primary" disabled={name.trim().length < 3} onClick={create}>
                Create key
              </button>
            </>
          }
        >
          <Field label="Who will use it">
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Power BI supply dashboard" />
          </Field>
          <Field label="Valid for (days)">
            <input type="number" min={1} max={730} value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Valid for days" />
          </Field>
          <ErrorBox error={err} />
        </Modal>
      )}
      {made && (
        <Modal title={`Key for ${made.name}`} onClose={() => setMade(null)} footer={<button className="primary" onClick={() => setMade(null)}>Done</button>}>
          <p>
            Copy it now. <strong>It is shown only now</strong>: the app keeps only a fingerprint of it.
          </p>
          <div className="key-box">
            <input readOnly value={made.key} aria-label="API key" onFocus={(e) => e.target.select()} />
            <button
              onClick={() => {
                navigator.clipboard?.writeText(made.key);
                toast("ok", "Key copied");
              }}
            >
              Copy
            </button>
          </div>
          <p className="small muted">Valid until {made.expires_on}.</p>
        </Modal>
      )}
    </>
  );
}

// ------------------------------------------------------------------ page
export default function IntegrationsPage() {
  const { data, error, reload } = useLoad<any>("/api/integrations");
  const [tab, setTab] = useState("connections");
  return (
    <div>
      <div className="page-head">
        <div>
          <h1>Integrations</h1>
          <p>Bring ERP data in on a schedule without uploading files, and let other systems read risk data.</p>
        </div>
      </div>
      <ErrorBox error={error} />
      {!data ? (
        <Skeleton rows={6} />
      ) : (
        <>
          <Chips
            value={tab}
            onChange={setTab}
            options={[
              { value: "connections", label: "ERP connections", count: data.connections.length || undefined },
              { value: "api", label: "API for other systems" },
            ]}
          />
          <div style={{ marginTop: 12 }}>{tab === "connections" ? <Connections info={data} reload={reload} /> : <ApiKeys manage={data.can_manage} />}</div>
        </>
      )}
    </div>
  );
}
