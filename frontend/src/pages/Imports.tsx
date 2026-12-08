import { useState } from "react";
import { api, fmt, qs } from "../api";
import { Badge, Card, ErrorBox, useLoad } from "../components";
import { can, useUser } from "../ctx";
import type { ImportBatchPage, ImportsInfo } from "../types";
import { Pager, useToast } from "../ui";

/** UTF-8 size, which is what the server measures. */
const byteSize = (text: string) => new Blob([text]).size;

export default function Imports() {
  const { data, error, reload: reloadInfo } = useLoad<ImportsInfo>("/api/imports");
  const [histEntity, setHistEntity] = useState("");
  const [histOffset, setHistOffset] = useState(0);
  const histUrl = `/api/imports/batches${qs({ entity: histEntity, limit: 20, offset: histOffset })}`;
  const hist = useLoad<ImportBatchPage>(histUrl, [histUrl]);
  const reload = () => {
    reloadInfo();
    hist.reload();
  };
  const { user, refresh } = useUser();
  const toast = useToast();
  const [entity, setEntity] = useState("po_lines");
  const [content, setContent] = useState("");
  const [filename, setFilename] = useState("paste.csv");
  // an Excel file is sent as it is (base64) and turned into CSV by the server
  const [excel, setExcel] = useState<{ name: string; b64: string; size: number } | null>(null);
  const [preview, setPreview] = useState<any>(null);
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);

  const maxBytes = data?.limits.max_bytes ?? Infinity;
  const tooBig = byteSize(content) > maxBytes;
  const onFile = async (f: File | undefined) => {
    if (!f) return;
    setErr(null);
    if (f.size > maxBytes) {
      // Refused before reading: a huge file is never loaded into the page.
      setErr(`${f.name} is ${fmt.bytes(f.size)}; the limit is ${fmt.bytes(maxBytes)}. Split it into smaller files.`);
      setContent("");
      setPreview(null);
      return;
    }
    setFilename(f.name);
    if (/\.xlsx$/i.test(f.name)) {
      const bytes = new Uint8Array(await f.arrayBuffer());
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      setExcel({ name: f.name, b64: btoa(bin), size: f.size });
      setContent("");
    } else {
      setExcel(null);
      setContent(await f.text());
    }
    setPreview(null);
    setResult(null);
  };
  const doPreview = async () => {
    setErr(null);
    setResult(null);
    try {
      setPreview(
        await api.post(`/api/imports/${entity}/preview`, excel ? { filename: excel.name, content_base64: excel.b64 } : { filename, content }),
      );
      reload();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const doCommit = async () => {
    setErr(null);
    try {
      const r = await api.post(`/api/imports/batches/${preview.batch_id}/commit`);
      setResult(r);
      toast("ok", `Imported: ${r.applied.create} created, ${r.applied.update} updated, ${r.applied.unchanged} unchanged${r.applied.error ? `, ${r.applied.error} skipped` : ""}.`);
      reload();
      refresh();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const valid = preview ? (preview.counts.create ?? 0) + (preview.counts.update ?? 0) : 0;

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Imports</h1>
          <p>Preview a CSV or Excel file, review row errors and unresolved mappings, then commit only valid rows. Re-imports update by natural key — no duplicates.</p>
        </div>
      </div>
      <ErrorBox error={error} />
      {data && (
        <div className="grid2">
          <Card title="1. Choose data and file">
            <div className="form-row">
              <label className="field">
                <span>Data type</span>
                <select
                  value={entity}
                  onChange={(e) => {
                    setEntity(e.target.value);
                    setPreview(null);
                  }}
                  aria-label="Import entity"
                >
                  {data.entities.map((e) => (
                    <option key={e}>{e}</option>
                  ))}
                </select>
              </label>
              <a className="btn" href={`/api/imports/templates/${entity}`} download={`${entity}.csv`}>
                Download template
              </a>
              <input
                type="file"
                accept=".csv,text/csv,.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                onChange={(e) => onFile(e.target.files?.[0])}
                aria-label="CSV or Excel file"
              />
            </div>
            <p className="small muted file-limit">
              Up to {fmt.bytes(data.limits.max_bytes)} and {fmt.n(data.limits.max_rows)} rows per file.
            </p>
            <p className="small muted">
              Columns: {data.templates[entity].map((c) => (data.required[entity].includes(c) ? `${c}*` : c)).join(", ")} (* required). Blank numeric
              cells mean unknown, not zero.
            </p>
            <p className="small muted">
              Excel (.xlsx): the sheet named <code>{entity}</code> is used, otherwise the first sheet. Its first row holds the column names; date cells
              become dates.
            </p>
            {excel ? (
              <div className="excel-chosen">
                <span>
                  📗 <strong>{excel.name}</strong> <span className="muted">({fmt.bytes(excel.size)})</span>
                </span>
                <button onClick={() => setExcel(null)}>Use CSV instead</button>
              </div>
            ) : (
              <textarea style={{ minHeight: 160, fontFamily: "monospace", fontSize: 12 }} value={content} onChange={(e) => setContent(e.target.value)} placeholder="…or paste CSV here" aria-label="CSV content" />
            )}
            {tooBig && (
              <div className="error-box">
                The pasted text is {fmt.bytes(byteSize(content))}; the limit is {fmt.bytes(maxBytes)}.
              </div>
            )}
            <button className="primary" disabled={(!content && !excel) || tooBig || !can(user, "analyst")} onClick={doPreview} style={{ marginTop: 8 }}>
              Preview
            </button>
            {!can(user, "analyst") && <span className="muted small"> Viewers cannot import.</span>}
            <ErrorBox error={err} />
          </Card>
          <Card title="Input freshness (last committed import)">
            <table className="dense">
              <tbody>
                {Object.entries(data.freshness).map(([k, v]) => (
                  <tr key={k}>
                    <td>{k}</td>
                    <td>{k.includes("snapshot") ? fmt.date(v) : fmt.dt(v)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>
      )}
      {preview && (
        <Card
          title={
            <>
              2. Preview batch #{preview.batch_id} — {preview.entity}
              {preview.sheet && <span className="muted small"> · Excel sheet “{preview.sheet}”</span>}
            </>
          }
          actions={
            !result && (
              <button className="primary" disabled={valid === 0 || preview.header_errors.length > 0} onClick={doCommit}>
                Commit {fmt.plural(valid, "valid row")}
              </button>
            )
          }
        >
          {preview.header_errors.map((h: string) => (
            <div key={h} className="error-box">
              {h}
            </div>
          ))}
          {preview.unknown_columns.length > 0 && <p className="small">Ignored columns: {preview.unknown_columns.join(", ")}</p>}
          <div className="stats">
            {["create", "update", "unchanged", "error"].map((k) => (
              <div key={k} className={`stat ${k === "error" && preview.counts.error ? "red" : ""}`}>
                <div className="stat-label">{k}</div>
                <div className="stat-value">{preview.counts[k] ?? 0}</div>
              </div>
            ))}
          </div>
          {result && (
            <div className="ok-box">
              Committed: {result.applied.create} created, {result.applied.update} updated, {result.applied.unchanged} unchanged, {result.applied.error} skipped with
              errors.
            </div>
          )}
          <div className="table-wrap" style={{ maxHeight: 420, overflowY: "auto" }}>
            <table className="dense">
              <thead>
                <tr>
                  <th>Line</th>
                  <th>Key</th>
                  <th>Action</th>
                  <th>Errors / unresolved mappings / changes</th>
                </tr>
              </thead>
              <tbody>
                {preview.rows
                  .slice()
                  .sort((a: any, b: any) => (a.action === "error" ? -1 : 0) - (b.action === "error" ? -1 : 0))
                  .map((r: any) => (
                    <tr key={r.line}>
                      <td>{r.line}</td>
                      <td>{r.key}</td>
                      <td>
                        <Badge value={r.action} />
                      </td>
                      <td className="small">
                        {r.errors.map((e: string) => (
                          <div key={e} style={{ color: "var(--red)" }}>
                            {e}
                          </div>
                        ))}
                        {r.unresolved.map((e: string) => (
                          <div key={e} style={{ color: "var(--amber)" }}>
                            unresolved: {e}
                          </div>
                        ))}
                        {Object.entries(r.changes).map(([k, v]: any) => (
                          <div key={k}>
                            {k}: {String(v[0])} → <strong>{String(v[1])}</strong>
                          </div>
                        ))}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      {data && (
        <Card
          title="Import history"
          actions={
            <select
              value={histEntity}
              onChange={(e) => {
                setHistEntity(e.target.value);
                setHistOffset(0);
              }}
              aria-label="Filter import history"
            >
              <option value="">All data types</option>
              {data.entities.map((e) => (
                <option key={e}>{e}</option>
              ))}
            </select>
          }
        >
          <div className="table-wrap">
          <table className="dense">
            <thead>
              <tr>
                <th>#</th>
                <th>Type</th>
                <th>File</th>
                <th>Status</th>
                <th>Previewed</th>
                <th>Committed</th>
                <th>By</th>
                <th>Result</th>
              </tr>
            </thead>
            <tbody>
              {(hist.data?.items ?? []).map((b) => (
                <tr key={b.id}>
                  <td>{b.id}</td>
                  <td>{b.entity}</td>
                  <td>{b.filename}</td>
                  <td>
                    <Badge value={b.status} />
                  </td>
                  <td>{fmt.dt(b.created_at)}</td>
                  <td>{fmt.dt(b.committed_at)}</td>
                  <td>{b.created_by}</td>
                  <td className="small">
                    {Object.entries((b.summary.applied ?? b.summary.counts ?? {}) as Record<string, number>)
                      .map(([k, v]) => `${k} ${v}`)
                      .join(" · ")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          {hist.data && <Pager total={hist.data.total} limit={hist.data.limit} offset={hist.data.offset} onChange={setHistOffset} />}
        </Card>
      )}
    </>
  );
}
