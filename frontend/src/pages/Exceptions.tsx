import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, Field, useLoad } from "../components";
import { can, useUser } from "../ctx";
import { Chips, Drawer, Empty, Help, Modal, Skeleton, useSort, useToast } from "../ui";
import { SavedViews } from "../team";

export const EXCEPTION_LABEL: Record<string, string> = {
  projected_shortage: "Projected shortage",
  po_pushed_out: "PO pushed out",
  po_pulled_in: "PO pulled in",
  po_late: "PO past due",
  po_unconfirmed: "PO unconfirmed",
  demand_increase: "Demand increase",
  demand_pull_in: "Demand pull-in",
  inventory_stale: "Stale inventory",
  inventory_missing: "Inventory missing",
  sourcing_missing: "No source",
  sourcing_incomplete: "Source data incomplete",
  backup_gap: "Backup too slow",
  qualification_expiring: "Qualification expiring",
  qualification_expired: "Qualification expired",
};

const GROUPS: { value: string; label: string; types: string[] }[] = [
  { value: "shortage", label: "Shortages", types: ["projected_shortage"] },
  { value: "po", label: "PO changes", types: ["po_pushed_out", "po_pulled_in", "po_late", "po_unconfirmed"] },
  { value: "demand", label: "Demand changes", types: ["demand_increase", "demand_pull_in"] },
  { value: "data", label: "Data quality", types: ["inventory_stale", "inventory_missing", "sourcing_missing", "sourcing_incomplete"] },
  { value: "resilience", label: "Resilience", types: ["backup_gap", "qualification_expiring", "qualification_expired"] },
];

const WHAT_TO_DO: Record<string, string> = {
  projected_shortage: "Check open POs and alternates for this part; run a scenario or expedite.",
  po_pushed_out: "Ask the supplier to recover the original date, or cover the gap from an alternate or another plant.",
  po_pulled_in: "Confirm the earlier date is real and the plant can receive it.",
  po_late: "Chase the supplier for a revised commitment and enter it, so the projection stops ignoring this PO.",
  po_unconfirmed: "Get supplier confirmation; until then the projection assumes it arrives on time.",
  demand_increase: "Confirm the increase with planning, then check whether supply covers it.",
  demand_pull_in: "Confirm the new dates with planning, then check whether supply covers it.",
  inventory_stale: "Refresh the inventory snapshot; results using it have medium confidence.",
  inventory_missing: "Import an inventory snapshot; stock is unknown, not zero.",
  sourcing_missing: "Record an approved source for this part at this plant.",
  sourcing_incomplete: "Fill in the missing source fields so scenarios and backup checks can calculate.",
  backup_gap: "Pre-activate the backup, add buffer stock, or verify assumed lead times.",
  qualification_expiring: "Request renewed evidence from the supplier before it lapses.",
  qualification_expired: "Get renewed evidence or record a restriction decision.",
};

export const STATUS_LABEL: Record<string, string> = {
  open: "Open",
  acknowledged: "Acknowledged",
  snoozed: "Snoozed",
  resolved: "Resolved",
  cleared: "Cleared",
};
export const STATUS_TONE: Record<string, string> = { open: "red", acknowledged: "blue", snoozed: "amber", resolved: "green", cleared: "gray" };

const EVENT_LABEL: Record<string, string> = {
  created: "Detected",
  acknowledged: "Acknowledged",
  assign: "Reassigned",
  snooze: "Snoozed",
  resolve: "Resolved",
  reopen: "Reopened",
  comment: "Comment",
  worsened: "Got worse",
  cleared: "Cleared by data",
  reappeared: "Came back",
  snooze_ended: "Snooze ended",
};

type ActKind = "acknowledge" | "assign" | "snooze" | "resolve" | "reopen";
const ACT: Record<ActKind, { label: string; title: string; noteLabel: string; noteRequired: boolean; primary?: boolean }> = {
  acknowledge: { label: "Acknowledge", title: "Acknowledge", noteLabel: "Note (optional): what are you doing about it?", noteRequired: false, primary: true },
  assign: { label: "Assign…", title: "Assign", noteLabel: "Note (optional)", noteRequired: false },
  snooze: { label: "Snooze…", title: "Snooze", noteLabel: "Why snooze it? *", noteRequired: true },
  resolve: { label: "Resolve…", title: "Resolve", noteLabel: "What was done? *", noteRequired: true },
  reopen: { label: "Reopen", title: "Reopen", noteLabel: "Why reopen? (optional)", noteRequired: false },
};

export const ago = (iso: string) => {
  const h = (Date.now() - new Date(iso + (iso.endsWith("Z") ? "" : "Z")).getTime()) / 3.6e6;
  if (h < 1) return `${Math.max(1, Math.round(h * 60))} min ago`;
  if (h < 48) return `${Math.round(h)} h ago`;
  return `${Math.round(h / 24)} days ago`;
};

export default function Exceptions() {
  const [sp, setSp] = useSearchParams();
  const { user, refresh: refreshSummary } = useUser();
  const toast = useToast();
  const analyst = can(user, "analyst");
  const status = sp.get("status") ?? "active";
  const { data, error, reload } = useLoad<any>(`/api/exceptions?status=${status}`, [status]);
  const hist = useLoad<any[]>("/api/exceptions/history?days=14");
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulk, setBulk] = useState<ActKind | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const openId = sp.get("item") ? Number(sp.get("item")) : null;
  const f = {
    group: sp.get("group") ?? "",
    type: sp.get("type") ?? "",
    plant: sp.get("plant") ?? "",
    severity: sp.get("severity") ?? "",
    owner: sp.get("owner") ?? "",
    moved: sp.get("moved") ?? "",
    fresh: sp.get("fresh") ?? "",
    late: sp.get("late") ?? "",
    q: sp.get("q") ?? "",
  };
  const setP = (k: string, v: string) => {
    const n = new URLSearchParams(sp);
    if (v) n.set(k, v);
    else n.delete(k);
    if (k === "group") n.delete("type");
    setSp(n, { replace: true });
  };
  useEffect(() => setSelected(new Set()), [status]);

  const all: any[] = data?.exceptions ?? [];
  const groupOf = (t: string) => GROUPS.find((g) => g.types.includes(t))?.value;
  const base = all.filter(
    (e) =>
      (!f.type || e.type === f.type) &&
      (!f.plant || e.plant_code === f.plant) &&
      (!f.severity || e.severity === f.severity) &&
      (!f.owner || e.owner === f.owner) &&
      (!f.moved || e.moves_shortage === true) &&
      (!f.fresh || e.is_new) &&
      (!f.late || e.sla_breached) &&
      (!f.q || (e.part_number + e.title + e.what_changed + e.part_description).toLowerCase().includes(f.q.toLowerCase())),
  );
  const rows = base.filter((e) => !f.group || groupOf(e.type) === f.group);
  const sevRank: Record<string, number> = { high: 0, medium: 1, low: 2 };
  const { sorted, th } = useSort(rows, undefined, {
    severity: (r: any) => sevRank[r.severity],
    part: (r: any) => r.part_number,
    shortage: (r: any) => r.shortage_date_now,
  });
  const uniq = (k: string) => Array.from(new Set(all.map((e) => e[k]))).sort() as string[];
  const activeFilters = Object.entries(f).filter(([, v]) => v).length;
  const selectable = sorted.filter((e) => e.status !== "cleared");
  const allSel = selectable.length > 0 && selectable.every((e) => selected.has(e.item_id));
  const toggle = (id: number) =>
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const changed = () => {
    reload();
    hist.reload();
    refreshSummary();
  };
  const c = data?.counts;

  const doRefresh = async () => {
    setRefreshing(true);
    try {
      const r = await api.post("/api/exceptions/refresh");
      toast("ok", `Queue recalculated: ${r.new} new, ${r.worsened} got worse, ${r.cleared} cleared.`);
      changed();
    } catch (e: any) {
      toast("error", e.message);
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Daily Exceptions</h1>
          <p>Work the list: acknowledge, assign, snooze or resolve. Items clear themselves when the data no longer shows the problem, and come back if they get worse.</p>
        </div>
        <div className="queue-meta">
          <SavedViews page="exceptions" />
          {hist.data && <Trend days={hist.data} />}
          <div className="small muted" style={{ textAlign: "right" }}>
            {data?.last_refresh ? (
              <>
                Queue updated {ago(data.last_refresh.at)}
                <br />
                by {data.last_refresh.by === "system" ? "the system" : data.last_refresh.by} · {data.last_refresh.trigger.replace(":", " ").replace("_", " ")}
              </>
            ) : (
              "…"
            )}
          </div>
          {analyst && (
            <button onClick={doRefresh} disabled={refreshing} title="Recalculate from the latest data">
              {refreshing ? "Recalculating…" : "↻ Recalculate"}
            </button>
          )}
        </div>
      </div>
      <ErrorBox error={error} />
      <div className="filters">
        <Chips
          value={status === "active" ? "" : status}
          onChange={(v) => setP("status", v)}
          options={[
            { value: "", label: "To work on", count: c?.active, tone: "red" },
            { value: "snoozed", label: "Snoozed", count: c?.snoozed },
            { value: "resolved", label: "Resolved", count: c?.resolved },
            { value: "cleared", label: "Cleared", count: c?.cleared },
            { value: "all", label: "Everything" },
          ]}
        />
      </div>
      {!data && <Skeleton rows={10} />}
      {data && (
        <>
          <div className="filters">
            <Chips
              value={f.group}
              onChange={(v) => setP("group", v)}
              options={[
                { value: "", label: "All types", count: base.length },
                ...GROUPS.map((g) => ({ value: g.value, label: g.label, count: base.filter((e) => g.types.includes(e.type)).length, tone: g.value === "shortage" ? "red" : "" })),
              ]}
            />
          </div>
          <div className="filters">
            <Chips value={f.owner === user!.username ? "me" : ""} onChange={(v) => setP("owner", v ? user!.username : "")} options={[{ value: "me", label: "Assigned to me", count: all.filter((e) => e.owner === user!.username).length }]} />
            <Chips value={f.fresh} onChange={(v) => setP("fresh", v)} options={[{ value: "1", label: "New (24 h)", count: all.filter((e) => e.is_new).length }]} />
            <Chips value={f.late} onChange={(v) => setP("late", v)} options={[{ value: "1", label: "Past response target", count: all.filter((e) => e.sla_breached).length, tone: "red" }]} />
            <Chips value={f.moved} onChange={(v) => setP("moved", v)} options={[{ value: "1", label: "Shortage date moved", count: all.filter((e) => e.moves_shortage).length }]} />
            <select value={f.severity} onChange={(e) => setP("severity", e.target.value)} aria-label="Severity filter">
              <option value="">Any severity</option>
              {["high", "medium", "low"].map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
            <select value={f.plant} onChange={(e) => setP("plant", e.target.value)} aria-label="Plant filter">
              <option value="">All plants</option>
              {uniq("plant_code").map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
            <select value={f.type} onChange={(e) => setP("type", e.target.value)} aria-label="Type filter">
              <option value="">Any type</option>
              {uniq("type").map((t) => (
                <option key={t} value={t}>
                  {EXCEPTION_LABEL[t] ?? t}
                </option>
              ))}
            </select>
            <select value={f.owner} onChange={(e) => setP("owner", e.target.value)} aria-label="Owner filter">
              <option value="">Any owner</option>
              {uniq("owner").map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
            <input placeholder="Search part or text" value={f.q} onChange={(e) => setP("q", e.target.value)} aria-label="Search exceptions" />
            {activeFilters > 0 && (
              <button
                onClick={() => {
                  const n = new URLSearchParams();
                  if (sp.get("status")) n.set("status", sp.get("status")!);
                  setSp(n, { replace: true });
                }}
              >
                Clear filters
              </button>
            )}
            <span className="muted small">
              {rows.length} of {all.length} · inputs refreshed {fmt.dt(data.freshness.po_lines)}
            </span>
          </div>
          {analyst && selected.size > 0 && (
            <div className="bulk-bar" role="toolbar" aria-label="Bulk actions">
              <strong>{selected.size} selected</strong>
              {(["acknowledge", "assign", "snooze", "resolve"] as ActKind[]).map((k) => (
                <button key={k} className={k === "acknowledge" ? "primary" : ""} onClick={() => setBulk(k)}>
                  {ACT[k].label}
                </button>
              ))}
              <button onClick={() => setSelected(new Set())}>Clear selection</button>
            </div>
          )}
          <Card>
            {sorted.length === 0 ? (
              <Empty icon="✓" title={status === "active" && activeFilters === 0 ? "Nothing to work on. Nice." : "No exceptions match"}>
                {activeFilters > 0 && "Try clearing the filters."}
              </Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      {analyst && (
                        <th style={{ width: 28 }}>
                          <input type="checkbox" aria-label="Select all" checked={allSel} onChange={() => setSelected(allSel ? new Set() : new Set(selectable.map((e) => e.item_id)))} />
                        </th>
                      )}
                      {th("key_date", "Date")}
                      {th("severity", "Severity")}
                      {th("part", "Part / plant")}
                      <th>What happened</th>
                      {th(
                        "shortage",
                        <>
                          Shortage date <Help term="firstShortage" />
                        </>,
                      )}
                      {th("impact_units", "Units", "num")}
                      {th("status", "Status")}
                      {th("owner", "Owner")}
                    </tr>
                  </thead>
                  <tbody>
                    {sorted.map((e: any) => (
                      <tr key={e.id} className={`clickable ${openId === e.item_id ? "selected" : ""} ${e.status === "cleared" ? "dim" : ""}`} onClick={() => setP("item", String(e.item_id))}>
                        {analyst && (
                          <td onClick={(ev) => ev.stopPropagation()}>
                            {e.status !== "cleared" && <input type="checkbox" aria-label={`Select ${e.part_number} ${e.type}`} checked={selected.has(e.item_id)} onChange={() => toggle(e.item_id)} />}
                          </td>
                        )}
                        <td style={{ whiteSpace: "nowrap" }}>{fmt.date(e.key_date)}</td>
                        <td>
                          <Badge value={e.severity} />
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <strong>{e.part_number}</strong> <Badge value={e.criticality} /> <span className="muted">@ {e.plant_code}</span>
                          <div className="muted small">{EXCEPTION_LABEL[e.type] ?? e.type}</div>
                        </td>
                        <td>
                          <div>
                            {e.is_new && <span className="new-tag">NEW</span>}
                            {e.title}
                            {e.data_gap && <Badge value="data gap" tone="amber" />}
                            {e.forecast_only && <Badge value="forecast only" tone="gray" />}
                          </div>
                          <div className="muted small">
                            {e.what_changed}
                            {e.comments > 0 && <span> · 💬 {e.comments}</span>}
                          </div>
                        </td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <ShortageCell e={e} />
                        </td>
                        <td className="num">{e.impact_units ? fmt.n(e.impact_units) : ""}</td>
                        <td style={{ whiteSpace: "nowrap" }}>
                          <StatusCell e={e} />
                        </td>
                        <td>{e.owner === user!.username ? <Badge value="me" tone="blue" /> : e.owner}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
      {openId && <ExceptionDrawer id={openId} onClose={() => setP("item", "")} onChanged={changed} />}
      {bulk && (
        <ActModal
          kind={bulk}
          count={selected.size}
          onClose={() => setBulk(null)}
          submit={async (body) => {
            await api.post("/api/exceptions-bulk", { ...body, action: bulk, item_ids: Array.from(selected) });
            toast("ok", `${ACT[bulk].title}: ${selected.size} item${selected.size === 1 ? "" : "s"} updated.`);
            setSelected(new Set());
            changed();
          }}
        />
      )}
    </>
  );
}

export function StatusCell({ e }: { e: any }) {
  return (
    <>
      <Badge value={STATUS_LABEL[e.status]} tone={STATUS_TONE[e.status]} />
      {e.status === "snoozed" && <div className="muted small">until {fmt.date(e.snoozed_until)}</div>}
      {e.sla_breached && (
        <div className="sla-late small" title={`Response target was ${fmt.dt(e.sla_due_at)}`}>
          ⏱ {Math.round(e.age_hours)} h, no response
        </div>
      )}
    </>
  );
}

function Trend({ days }: { days: any[] }) {
  if (days.length === 0) return null;
  const max = Math.max(1, ...days.map((d) => d.active));
  const w = 10;
  const h = 34;
  return (
    <svg width={days.length * (w + 3)} height={h} className="trend" role="img" aria-label="Exceptions to work on, by day">
      {days.map((d, i) => {
        const tot = Math.max(1, (d.active / max) * (h - 2));
        const hi = (d.active_high / max) * (h - 2);
        return (
          <g key={d.date}>
            <title>{`${fmt.date(d.date)}: ${d.active} to work on (${d.active_high} high) · +${d.new} new · −${d.cleared} cleared`}</title>
            <rect x={i * (w + 3)} y={h - tot} width={w} height={tot} className="trend-all" />
            <rect x={i * (w + 3)} y={h - hi} width={w} height={hi} className="trend-high" />
          </g>
        );
      })}
    </svg>
  );
}

export function ExceptionDrawer({ id, onClose, onChanged }: { id: number; onClose: () => void; onChanged: () => void }) {
  const { user } = useUser();
  const nav = useNavigate();
  const toast = useToast();
  const analyst = can(user, "analyst");
  const { data: e, error, reload } = useLoad<any>(`/api/exceptions/${id}`, [id]);
  const [act, setAct] = useState<ActKind | null>(null);
  const [comment, setComment] = useState("");
  const [posting, setPosting] = useState(false);
  const post = async (kind: string, body: any) => {
    await api.post(`/api/exceptions/${id}/${kind}`, body);
    reload();
    onChanged();
  };
  const actions: ActKind[] = !e
    ? []
    : e.status === "open"
      ? ["acknowledge", "assign", "snooze", "resolve"]
      : e.status === "acknowledged"
        ? ["assign", "snooze", "resolve", "reopen"]
        : e.status === "snoozed" || e.status === "resolved"
          ? ["reopen", "assign"]
          : [];

  return (
    <Drawer
      title={
        e ? (
          <>
            <Badge value={e.severity} /> {EXCEPTION_LABEL[e.type] ?? e.type}
          </>
        ) : (
          "Exception"
        )
      }
      onClose={onClose}
    >
      <ErrorBox error={error} />
      {!e ? (
        <Skeleton rows={6} />
      ) : (
        <>
          <h2 style={{ marginTop: 0 }}>
            {e.part_number} @ {e.plant_code} <Badge value={e.criticality} title="Part criticality" />
          </h2>
          <p className="muted" style={{ marginTop: -6 }}>
            {e.part_description}
          </p>
          <div className="status-line">
            <StatusCell e={e} />
            <span className="muted small">
              Owner <strong>{e.owner}</strong>
              {e.owner_set_by_user && " (assigned)"} · first seen {ago(e.first_seen_at)}
              {e.occurrences > 1 && ` · came back ${e.occurrences - 1}×`}
            </span>
          </div>
          {analyst && actions.length > 0 && (
            <div className="action-row">
              {actions.map((k) => (
                <button
                  key={k}
                  className={ACT[k].primary ? "primary" : ""}
                  onClick={async () => {
                    if (k === "acknowledge") {
                      try {
                        await post("acknowledge", {});
                        toast("ok", "Acknowledged. The response clock has stopped.");
                      } catch (x: any) {
                        toast("error", x.message);
                      }
                    } else setAct(k);
                  }}
                >
                  {ACT[k].label}
                </button>
              ))}
            </div>
          )}
          {e.status === "cleared" && <div className="verdict good">The latest data no longer shows this problem, so it cleared itself. It will come back if the condition returns.</div>}

          <p>
            <strong>{e.title}</strong>
          </p>
          <p>{e.what_changed}</p>
          {e.previous_commit_date && (
            <dl className="kv">
              <dt>Original commitment</dt>
              <dd>{fmt.date(e.original_commit_date)}</dd>
              <dt>Previous commitment</dt>
              <dd>{fmt.date(e.previous_commit_date)}</dd>
              <dt>Revised commitment</dt>
              <dd>
                <strong>{fmt.date(e.revised_commit_date)}</strong>
              </dd>
              <dt>Change recorded</dt>
              <dd>{fmt.dt(e.changed_at)}</dd>
            </dl>
          )}
          {e.moves_shortage !== null && e.moves_shortage !== undefined && (
            <div className={`verdict ${e.moves_shortage ? "bad" : "good"}`} style={{ marginTop: 12 }}>
              First shortage: {e.shortage_date_before ? fmt.date(e.shortage_date_before) : "none"} → <strong>{e.shortage_date_now ? fmt.date(e.shortage_date_now) : "none"}</strong>
              {e.moves_shortage ? " — this change moved the shortage date." : " — no change to the shortage date."}
            </div>
          )}
          <h4>Suggested next step</h4>
          <p>{WHAT_TO_DO[e.type]}</p>
          <div style={{ marginTop: 8 }}>
            <button className="primary" onClick={() => nav(e.record.link)}>
              Open {e.record.link.startsWith("/suppliers") ? "supplier" : "part & plan"} →
            </button>
            <Link to="/incidents?new=1" className="btn" style={{ marginLeft: 6 }}>
              Record an outage
            </Link>
          </div>

          <h4 style={{ marginTop: 20 }}>Activity</h4>
          <ol className="timeline">
            {[...e.events].reverse().map((ev: any) => (
              <li key={ev.id} className={`tl-${ev.kind}`}>
                <div className="tl-head">
                  <strong>{EVENT_LABEL[ev.kind] ?? ev.kind}</strong>
                  <span className="muted small">
                    {ev.by} · {fmt.dt(ev.at)}
                  </span>
                </div>
                {ev.note && <div className="tl-note">{ev.note}</div>}
                {ev.kind === "snooze" && ev.details?.until && <div className="muted small">until {fmt.date(ev.details.until)}</div>}
              </li>
            ))}
          </ol>
          {analyst && (
            <div className="comment-box">
              <textarea placeholder="Add a comment for the team…" value={comment} onChange={(x) => setComment(x.target.value)} aria-label="Comment" />
              <button
                disabled={!comment.trim() || posting}
                onClick={async () => {
                  setPosting(true);
                  try {
                    await post("comment", { note: comment });
                    setComment("");
                  } catch (x: any) {
                    toast("error", x.message);
                  } finally {
                    setPosting(false);
                  }
                }}
              >
                Comment
              </button>
            </div>
          )}
        </>
      )}
      {act && e && (
        <ActModal
          kind={act}
          count={1}
          current={e}
          onClose={() => setAct(null)}
          submit={async (body) => {
            await post(act, body);
            toast("ok", `${ACT[act].title}: done.`);
          }}
        />
      )}
    </Drawer>
  );
}

function ActModal({ kind, count, current, onClose, submit }: { kind: ActKind; count: number; current?: any; onClose: () => void; submit: (body: any) => Promise<void> }) {
  const { meta } = useUser();
  const a = ACT[kind];
  const today: string = meta?.today ?? new Date().toISOString().slice(0, 10);
  const plus = (n: number) => {
    const d = new Date(today + "T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  };
  const [note, setNote] = useState("");
  const [owner, setOwner] = useState("");
  const [until, setUntil] = useState(plus(3));
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const users: any[] = useMemo(() => (meta?.users ?? []).filter((u: any) => u.role !== "viewer"), [meta]);
  const ok = (!a.noteRequired || note.trim()) && (kind !== "assign" || owner) && (kind !== "snooze" || until);
  const go = async () => {
    setErr(null);
    setBusy(true);
    try {
      await submit({ note, owner: owner || undefined, until: kind === "snooze" ? until : undefined });
      onClose();
    } catch (x: any) {
      setErr(x.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`${a.title}${count > 1 ? ` ${count} items` : ""}`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!ok || busy} onClick={go}>
            {busy ? "Saving…" : a.title}
          </button>
        </>
      }
    >
      {current && (
        <p className="muted" style={{ marginTop: 0 }}>
          {current.part_number} @ {current.plant_code} — {current.title}
        </p>
      )}
      {kind === "assign" && (
        <Field label="Assign to *">
          <select value={owner} onChange={(x) => setOwner(x.target.value)} autoFocus aria-label="Assign to">
            <option value="">Choose a person…</option>
            {users.map((u) => (
              <option key={u.username} value={u.username} disabled={!!current && u.username === current.owner}>
                {u.display_name} ({u.username}, {u.role})
              </option>
            ))}
          </select>
        </Field>
      )}
      {kind === "snooze" && (
        <>
          <Field label="Snooze until *">
            <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
              <input type="date" value={until} min={plus(1)} max={plus(30)} onChange={(x) => setUntil(x.target.value)} aria-label="Snooze until" />
              {[1, 3, 7, 14].map((n) => (
                <button key={n} type="button" className={until === plus(n) ? "chip on" : "chip"} onClick={() => setUntil(plus(n))}>
                  +{n} d
                </button>
              ))}
            </div>
          </Field>
          <p className="muted small">It comes back on {fmt.date(until)}, or sooner if it gets worse (higher severity or an earlier shortage date).</p>
        </>
      )}
      {kind === "resolve" && <p className="muted small">If the data still shows the problem and it gets worse, it reopens automatically. If the data stops showing it, it clears.</p>}
      <div style={{ marginTop: 8 }}>
        <Field label={a.noteLabel}>
          <textarea autoFocus={kind !== "assign"} value={note} onChange={(x) => setNote(x.target.value)} aria-label="Note" />
        </Field>
      </div>
      <ErrorBox error={err} />
    </Modal>
  );
}

function ShortageCell({ e }: { e: any }) {
  if (e.moves_shortage === null || e.moves_shortage === undefined) return e.shortage_date_now ? <>{fmt.date(e.shortage_date_now)}</> : <span className="muted">—</span>;
  return (
    <>
      <span className="muted">{e.shortage_date_before ? fmt.date(e.shortage_date_before) : "none"}</span>
      <span className="arrow">→</span>
      <strong>{e.shortage_date_now ? fmt.date(e.shortage_date_now) : "none"}</strong> {e.moves_shortage ? <Badge value="moved" tone="red" /> : <Badge value="same" tone="gray" />}
    </>
  );
}
