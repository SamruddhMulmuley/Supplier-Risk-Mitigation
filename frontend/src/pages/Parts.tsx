import { useState } from "react";
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { api, fmt } from "../api";
import {
  Badge,
  Card,
  Confidence,
  DayTable,
  ErrorBox,
  ProjectionChart,
  useLoad,
} from "../components";
import { can, useUser } from "../ctx";
import { Help, Skeleton, useSort, useToast } from "../ui";
import type { PartRow } from "../types";
import { PartChainCard } from "./Chain";
import { PartContainmentsCard } from "./Quality";
import { PartCommodityTable } from "./Signals";
import { EXCEPTION_LABEL, STATUS_LABEL, STATUS_TONE } from "./Exceptions";

export default function Parts() {
  const { data, error } = useLoad<PartRow[]>("/api/parts");
  const nav = useNavigate();
  const { meta } = useUser();
  const crit: Record<string, number> = { A: 0, B: 1, C: 2 };
  const { sorted, th } = useSort(
    data ?? [],
    { key: "criticality" },
    { criticality: (r: any) => crit[r.criticality] },
  );
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Parts &amp; Sources</h1>
          <p>
            Approved sources are linked by supplier site, part and buying plant.
          </p>
        </div>
      </div>
      <ErrorBox error={error} />
      <Card>
        <table>
          <thead>
            <tr>
              {th("part_number", "Part")}
              {th("criticality", "Crit.")}
              <th>Rev</th>
              <th>UoM</th>
              {meta.plants.map((p: any) => (
                <th key={p.id}>Sources @ {p.code}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {!data && (
              <tr>
                <td colSpan={6}>
                  <Skeleton />
                </td>
              </tr>
            )}
            {sorted.map((p: any) => (
              <tr key={p.id}>
                <td>
                  <strong>{p.part_number}</strong>{" "}
                  <span className="muted">{p.description}</span>
                </td>
                <td>
                  <Badge value={p.criticality} />
                </td>
                <td>{p.current_revision}</td>
                <td>{p.uom}</td>
                {meta.plants.map((pl: any) => {
                  const s = p.sources_by_plant[pl.code] ?? [];
                  return (
                    <td
                      key={pl.id}
                      className="clickable"
                      onClick={() => nav(`/parts/${p.id}?plant=${pl.id}`)}
                    >
                      <Link to={`/parts/${p.id}?plant=${pl.id}`}>
                        {s.length === 0 ? (
                          <span className="muted">no source</span>
                        ) : null}
                      </Link>
                      {s.map((x: any) => (
                        <div key={x.site_code}>
                          <Link to={`/parts/${p.id}?plant=${pl.id}`}>
                            {x.site_code}
                          </Link>{" "}
                          <Badge value={x.role} />{" "}
                          {x.approval_status !== "approved" && (
                            <Badge value={x.approval_status} />
                          )}
                          {x.incomplete.length > 0 && (
                            <Badge
                              value={`missing: ${x.incomplete.join(", ")}`}
                              tone="amber"
                            />
                          )}
                        </div>
                      ))}
                      {s.length === 1 && (
                        <Badge value="single-sourced" tone="red" />
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
    </>
  );
}

export function PartDetail() {
  const { id } = useParams();
  const [sp, setSp] = useSearchParams();
  const { meta, user } = useUser();
  const nav = useNavigate();
  const plantId = sp.get("plant") ?? String(meta.plants[0].id);
  const { data, error, reload } = useLoad<any>(
    `/api/parts/${id}?plant_id=${plantId}&horizon=28`,
    [plantId],
  );
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Skeleton rows={10} />;
  const p = data.projection;
  return (
    <>
      <div className="page-head">
        <div>
          <div className="muted small">
            <Link to="/parts">Parts &amp; Sources</Link> /{" "}
            {data.part.part_number}
          </div>
          <h1>
            {data.part.part_number} — {data.part.description}{" "}
            <Badge value={data.part.criticality} title="Part criticality" />
          </h1>
          <p>
            Revision {data.part.current_revision} · base unit {data.part.uom}
            {Object.keys(data.part.uom_conversions ?? {}).length > 0 &&
              ` · conversions: ${Object.entries(data.part.uom_conversions)
                .map(([k, v]) => `1 ${k} = ${v} ${data.part.uom}`)
                .join(", ")}`}
          </p>
        </div>
        <label>
          Buying plant{" "}
          <select
            value={plantId}
            onChange={(e) => setSp({ plant: e.target.value })}
            aria-label="Plant"
          >
            {meta.plants.map((pl: any) => (
              <option key={pl.id} value={pl.id}>
                {pl.code} — {pl.name}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="stats">
        <div className="stat">
          <div className="stat-label">
            Usable stock <Help term="usable" />
          </div>
          <div className="stat-value">
            {data.inventory ? fmt.n(data.inventory.usable_qty) : "unknown"}
          </div>
          <div className="stat-sub">
            {data.inventory
              ? `as of ${fmt.date(data.inventory.as_of)}; ${fmt.n(data.inventory.quarantined_qty)} quarantined (excluded)`
              : "no inventory snapshot — not zero"}
          </div>
        </div>
        <div className={`stat ${p.first_shortage_date ? "red" : "green"}`}>
          <div className="stat-label">First shortage (28 d, current plan)</div>
          <div className="stat-value">
            {p.first_shortage_date ? fmt.date(p.first_shortage_date) : "none"}
          </div>
          <div className="stat-sub">
            {p.first_shortage_day
              ? `day ${p.first_shortage_day}; ending backlog ${fmt.n(p.ending_backlog)}`
              : ""}
          </div>
        </div>
        <ShortageCostStat
          part={data.part}
          canEdit={can(user, "analyst")}
          onSaved={reload}
        />
        <div className="stat">
          <div className="stat-label">Plant</div>
          <div className="stat-value" style={{ fontSize: 15 }}>
            {data.plant.code}
          </div>
          <div className="stat-sub">
            inspection {data.plant.inspection_days} d
          </div>
        </div>
      </div>
      <Confidence c={data.confidence} />

      {data.lots?.length > 0 && (
        <>
          <h2>Held lots at {data.plant.code}</h2>
          <Card>
            <p className="muted small" style={{ marginTop: 0 }}>
              On site but not usable until released, so they are not counted in
              usable stock. In an outage what-if you can add “Release a held
              lot” as a response.
            </p>
            <table className="dense">
              <thead>
                <tr>
                  <th>Lot</th>
                  <th className="num">Qty</th>
                  <th>Status</th>
                  <th>Reason</th>
                  <th>Expected release</th>
                  <th>As of</th>
                </tr>
              </thead>
              <tbody>
                {data.lots.map((l: any) => (
                  <tr key={l.id}>
                    <td>{l.lot_number}</td>
                    <td className="num">{fmt.n(l.qty)}</td>
                    <td>
                      <Badge value={l.status} tone="amber" />
                    </td>
                    <td>{l.hold_reason ?? "—"}</td>
                    <td>
                      {l.expected_release_date ? (
                        fmt.date(l.expected_release_date)
                      ) : (
                        <Badge value="unknown" />
                      )}
                    </td>
                    <td>{fmt.date(l.as_of)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </>
      )}

      <h2>Approved sources at {data.plant.code}</h2>
      {data.sources.length === 0 && (
        <div className="error-box">
          No approved source on record for this part at this plant.
        </div>
      )}
      {data.sources.map((s: any) => (
        <SourceCard
          key={s.id}
          s={s}
          canEdit={can(user, "analyst")}
          isApprover={can(user, "approver")}
          onSaved={reload}
        />
      ))}

      <h2>Backup readiness</h2>
      <Readiness br={data.backup_readiness} />

      <h2>Downstream and upstream</h2>
      {data.chain && <PartChainCard chain={data.chain} />}

      <h2>Quality</h2>
      <PartContainmentsCard items={data.containments ?? []} partId={data.part.id} />
      {data.commodities?.length > 0 && <PartCommodityTable rows={data.commodities} title="Raw-material price moves" />}

      <h2>Projection — current plan</h2>
      <Card>
        <ProjectionChart
          series={[{ label: "Current plan", color: "#1f5fbf", rows: p.rows }]}
          height={180}
        />
        <details>
          <summary>Daily table</summary>
          <DayTable rows={p.rows} firstShortageDay={p.first_shortage_day} />
        </details>
      </Card>

      {data.exceptions?.length > 0 && (
        <>
          <h2>Exceptions for this part at {data.plant.code}</h2>
          <Card>
            {data.exceptions.map((e: any) => (
              <div
                key={e.id}
                className="list-item"
                onClick={() => nav(`/exceptions?status=all&item=${e.item_id}`)}
              >
                <Badge value={e.severity} />
                <div style={{ flex: 1 }}>
                  <strong>{EXCEPTION_LABEL[e.type] ?? e.type}</strong>{" "}
                  <Badge
                    value={STATUS_LABEL[e.status]}
                    tone={STATUS_TONE[e.status]}
                  />
                  <div className="small">{e.title}</div>
                </div>
                <span className="muted small">owner {e.owner}</span>
              </div>
            ))}
          </Card>
        </>
      )}

      <h2>Purchase-order lines</h2>
      <Card>
        <table>
          <thead>
            <tr>
              <th>PO line</th>
              <th>Site</th>
              <th className="num">Qty</th>
              <th>Original commit</th>
              <th>Previous</th>
              <th>Current commit</th>
              <th>Status</th>
              <th>Buyer</th>
              <th>Commit history (import time)</th>
            </tr>
          </thead>
          <tbody>
            {data.po_lines.map((x: any) => (
              <tr key={x.id}>
                <td>{x.ref}</td>
                <td>{x.site_code}</td>
                <td className="num">
                  {fmt.n(x.qty)} {x.uom}
                </td>
                <td>{fmt.date(x.original_commit_date)}</td>
                <td>{fmt.date(x.previous_commit_date)}</td>
                <td>
                  <strong>{fmt.date(x.commit_date)}</strong>
                </td>
                <td>
                  <Badge value={x.status} />{" "}
                  {!x.confirmed && <Badge value="unconfirmed" tone="amber" />}{" "}
                  {x.in_transit && <Badge value="in transit" tone="blue" />}
                </td>
                <td>{x.buyer}</td>
                <td className="small">
                  {x.history.map((h: any, i: number) => (
                    <div key={i}>
                      {fmt.date(h.commit_date)}{" "}
                      <span className="muted">
                        recorded {fmt.dt(h.recorded_at)}
                      </span>
                    </div>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <h2>
        Demand changes{" "}
        <Help text="Every change to this plant's demand schedule after it was first loaded: quantity edits and newly added dates, with the import that brought them in." />
      </h2>
      <Card>
        {data.demand_history.length === 0 ? (
          <p className="muted" style={{ margin: 0 }}>
            No changes since the schedule was first loaded.
          </p>
        ) : (
          <table className="dense">
            <thead>
              <tr>
                <th>Demand date</th>
                <th className="num">Was</th>
                <th className="num">Now</th>
                <th className="num">Change</th>
                <th>Recorded</th>
                <th>Import</th>
              </tr>
            </thead>
            <tbody>
              {data.demand_history.map((h: any, i: number) => (
                <tr key={i}>
                  <td>{fmt.date(h.demand_date)}</td>
                  <td className="num">
                    {h.old_qty === null ? (
                      <span className="muted">none</span>
                    ) : (
                      fmt.n(h.old_qty)
                    )}
                  </td>
                  <td className="num">{fmt.n(h.new_qty)}</td>
                  <td
                    className="num"
                    style={{
                      color:
                        h.delta > 0
                          ? "var(--red)"
                          : h.delta < 0
                            ? "var(--green)"
                            : undefined,
                    }}
                  >
                    {h.delta > 0 ? "+" : ""}
                    {fmt.n(h.delta)}
                  </td>
                  <td>{fmt.dt(h.recorded_at)}</td>
                  <td className="muted">batch #{h.batch_id}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function ShortageCostStat({
  part,
  canEdit,
  onSaved,
}: {
  part: any;
  canEdit: boolean;
  onSaved: () => void;
}) {
  const toast = useToast();
  const [edit, setEdit] = useState(false);
  const [v, setV] = useState<string>("");
  const save = async () => {
    try {
      await api.patch(`/api/parts/${part.id}`, {
        shortage_cost_per_unit_day: v === "" ? null : Number(v),
      });
      toast(
        "ok",
        v === ""
          ? "Cost of being short cleared (unknown)."
          : `Cost of being short set to ${fmt.money(Number(v))} per unit per day.`,
      );
      setEdit(false);
      onSaved();
    } catch (e: any) {
      toast("error", e.message);
    }
  };
  const cur = part.shortage_cost_per_unit_day;
  return (
    <div className="stat">
      <div className="stat-label">
        Cost of being short <Help term="shortageCost" />
      </div>
      {edit ? (
        <div className="form-row" style={{ margin: "4px 0 0" }}>
          <input
            type="number"
            min={0}
            style={{ width: 90 }}
            value={v}
            onChange={(e) => setV(e.target.value)}
            aria-label="Cost of being short per unit per day"
            autoFocus
            onKeyDown={(e) => e.key === "Enter" && save()}
          />
          <button className="primary" onClick={save}>
            Save
          </button>
          <button onClick={() => setEdit(false)}>Cancel</button>
        </div>
      ) : (
        <>
          <div className="stat-value">
            {cur == null ? "unknown" : fmt.money(cur)}
          </div>
          <div className="stat-sub">
            per unit per day{" "}
            {canEdit && (
              <button
                className="link-btn"
                onClick={() => {
                  setV(cur == null ? "" : String(cur));
                  setEdit(true);
                }}
              >
                {cur == null ? "set" : "change"}
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}

const EDIT_FIELDS: [string, string, "num" | "text" | "tool"][] = [
  ["approved_revision", "Approved revision", "text"],
  ["activation_days", "Activation (d)", "num"],
  ["production_days", "Production (d)", "num"],
  ["transit_days", "Transit (d)", "num"],
  ["tooling_status", "Tooling", "tool"],
  ["tooling_lead_days", "Tooling lead (d)", "num"],
  ["requalification_days", "Requal. (d)", "num"],
  ["unit_price", "Unit price", "num"],
  ["premium_per_unit", "Premium / unit", "num"],
  ["freight_cost", "Freight", "num"],
  ["min_order_qty", "Min order", "num"],
  ["order_multiple", "Order multiple", "num"],
];
const OPTIONAL = new Set(["min_order_qty", "order_multiple"]); // blank = no constraint, not unknown

function SourceCard({ s, canEdit, isApprover, onSaved }: any) {
  const toast = useToast();
  const [edit, setEdit] = useState(false);
  const [f, setF] = useState<any>({});
  const [err, setErr] = useState<string | null>(null);
  const start = () => {
    setF(
      Object.fromEntries(
        EDIT_FIELDS.map(([k]) => [k, s[k] ?? ""]).concat([
          ["verified_fields", s.verified_fields ?? []],
          ["approval_status", s.approval_status],
        ]),
      ),
    );
    setEdit(true);
  };
  const save = async () => {
    setErr(null);
    const body: any = {};
    for (const [k, , t] of EDIT_FIELDS)
      body[k] = f[k] === "" ? null : t === "num" ? Number(f[k]) : f[k];
    body.verified_fields = f.verified_fields;
    if (isApprover) body.approval_status = f.approval_status;
    try {
      await api.patch(`/api/sources/${s.id}`, body);
      toast(
        "ok",
        `${s.site_code} source data saved and recorded in the audit log.`,
      );
      setEdit(false);
      onSaved();
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const vf = new Set(s.verified_fields ?? []);
  return (
    <Card
      title={
        <>
          {s.site_code} — {s.site_name}{" "}
          <span className="muted">({s.supplier})</span> <Badge value={s.role} />{" "}
          <Badge value={s.approval_status} />
        </>
      }
      actions={
        canEdit && !edit && <button onClick={start}>Edit source data</button>
      }
    >
      {!edit ? (
        <>
          <table className="dense">
            <thead>
              <tr>
                {EDIT_FIELDS.map(([k, l]) => (
                  <th key={k}>{l}</th>
                ))}
                <th>Capacity pool</th>
                <th>Buyer</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                {EDIT_FIELDS.map(([k]) => (
                  <td key={k}>
                    {(s[k] === null || s[k] === undefined) &&
                    OPTIONAL.has(k) ? (
                      <span className="muted">none</span>
                    ) : s[k] === null ||
                      s[k] === undefined ||
                      s[k] === "unknown" ? (
                      <Badge value="unknown" />
                    ) : (
                      <>
                        {String(s[k])}{" "}
                        {vf.has(k) ? (
                          <Badge value="verified" />
                        ) : (
                          [
                            "activation_days",
                            "production_days",
                            "transit_days",
                            "tooling_status",
                          ].includes(k) && <Badge value="assumed" />
                        )}
                      </>
                    )}
                  </td>
                ))}
                <td>
                  {s.pool ? (
                    <>
                      {s.pool.code}: {fmt.n(s.pool.capacity_units)}/
                      {s.pool.period_days}d{" "}
                      <Badge value={s.pool.verified ? "verified" : "assumed"} />
                      <div className="small">
                        available {fmt.n(s.pool.available)}
                      </div>
                      {s.pool.note && (
                        <div
                          className="small"
                          style={{ color: "var(--amber)" }}
                        >
                          {s.pool.note}
                        </div>
                      )}
                    </>
                  ) : (
                    <Badge value="unknown" />
                  )}
                </td>
                <td>{s.buyer}</td>
              </tr>
            </tbody>
          </table>
          {s.incomplete.length > 0 && (
            <div className="small" style={{ marginTop: 6 }}>
              <Badge value="incomplete" tone="amber" /> Missing:{" "}
              {s.incomplete.join(", ")}
            </div>
          )}
          {s.closures?.length > 0 && (
            <div className="small" style={{ marginTop: 6 }}>
              <Badge value="supplier calendar" tone="amber" />{" "}
              <Help term="calendar" />{" "}
              {s.closures
                .map(
                  (c: any) =>
                    `${fmt.date(c.start)}${c.end !== c.start ? ` – ${fmt.date(c.end)}` : ""} ${c.reason ?? "closed"}`,
                )
                .join(" · ")}
            </div>
          )}
        </>
      ) : (
        <>
          <div className="form-row">
            {EDIT_FIELDS.map(([k, l, t]) => (
              <label key={k} className="field">
                <span>{l}</span>
                {t === "tool" ? (
                  <select
                    value={f[k]}
                    onChange={(e) => setF({ ...f, [k]: e.target.value })}
                  >
                    {["ready", "not_ready", "unknown"].map((o) => (
                      <option key={o}>{o}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    style={{ width: 100 }}
                    value={f[k]}
                    onChange={(e) => setF({ ...f, [k]: e.target.value })}
                    placeholder="unknown"
                  />
                )}
                {[
                  "activation_days",
                  "production_days",
                  "transit_days",
                  "tooling_status",
                ].includes(k) && (
                  <small>
                    <input
                      type="checkbox"
                      checked={f.verified_fields.includes(k)}
                      onChange={(e) =>
                        setF({
                          ...f,
                          verified_fields: e.target.checked
                            ? [...f.verified_fields, k]
                            : f.verified_fields.filter((x: string) => x !== k),
                        })
                      }
                    />{" "}
                    verified
                  </small>
                )}
              </label>
            ))}
            <label className="field">
              <span>Approval status</span>
              <select
                disabled={!isApprover}
                value={f.approval_status}
                onChange={(e) =>
                  setF({ ...f, approval_status: e.target.value })
                }
              >
                {["approved", "conditional", "pending", "disqualified"].map(
                  (o) => (
                    <option key={o}>{o}</option>
                  ),
                )}
              </select>
              {!isApprover && <small>approver only</small>}
            </label>
          </div>
          <p className="muted small">
            Blank = unknown (not zero). Changes are recorded in the audit log.
          </p>
          <ErrorBox error={err} />
          <button className="primary" onClick={save}>
            Save
          </button>
          <button onClick={() => setEdit(false)}>Cancel</button>
        </>
      )}
    </Card>
  );
}

export function Readiness({ br }: { br: any }) {
  if (!br.backups?.length)
    return (
      <Card>
        <Badge value="no backup" /> {br.message}
      </Card>
    );
  return (
    <>
      {br.backups.map((b: any) => (
        <Card
          key={b.source_id}
          title={
            <>
              Hypothetical: primary {br.primary_site ?? "?"} down from{" "}
              {fmt.date(br.start_date)} → backup {b.site_code}{" "}
              <Badge value={b.status} />
            </>
          }
        >
          <div className="stats">
            <div className="stat">
              <div className="stat-label">
                Time-to-Survive <Help term="tts" />
              </div>
              <div className="stat-value">
                {b.time_to_survive_days !== null && b.time_to_survive_days !== undefined
                  ? fmt.plural(b.time_to_survive_days, "day")
                  : "beyond horizon"}
              </div>
              <div className="stat-sub">{b.first_uncovered_date ? `runs out day ${b.first_uncovered_day} · ${fmt.date(b.first_uncovered_date)}` : "no shortage in the horizon"}</div>
            </div>
            <div className="stat">
              <div className="stat-label">
                Time-to-Recover <Help term="ttr" />
              </div>
              <div className="stat-value">
                {b.time_to_recover_days !== null && b.time_to_recover_days !== undefined
                  ? fmt.plural(b.time_to_recover_days, "day")
                  : "unknown"}
              </div>
              <div className="stat-sub">
                {b.earliest_backup_usable_day
                  ? `backup usable day ${b.earliest_backup_usable_day} · ${fmt.date(b.earliest_backup_usable_date)} · gated by ${b.gating_constraint}`
                  : `missing: ${b.unknown_inputs.join(", ")}`}
              </div>
            </div>
            <div
              className={`stat ${b.uncovered_days === null ? "amber" : b.uncovered_days ? "red" : "green"}`}
            >
              <div className="stat-label">
                Gap (days) <Help term="uncovered" />
              </div>
              <div className="stat-value">{b.uncovered_days ?? "unknown"}</div>
              <div className="stat-sub">
                {b.uncovered_days
                  ? `day ${b.first_uncovered_day}–${b.earliest_backup_usable_day - 1} (${fmt.date(b.uncovered_from)} – ${fmt.date(b.uncovered_to)})`
                  : ""}
              </div>
            </div>
            <div className="stat">
              <div className="stat-label">Units short before backup</div>
              <div className="stat-value">
                {b.units_short_before_backup === null
                  ? "unknown"
                  : fmt.n(b.units_short_before_backup)}
              </div>
            </div>
          </div>
          <div className="grid2">
            <div>
              <h4>
                Inputs <Help term="verified" />
              </h4>
              <table className="dense">
                <tbody>
                  {b.inputs.map((i: any) => (
                    <tr key={i.key}>
                      <td>{i.input}</td>
                      <td>{i.value === null ? "unknown" : String(i.value)}</td>
                      <td>
                        <Badge value={i.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div>
              <h4>What would close the gap</h4>
              <ul className="tight small">
                {b.what_would_close_gap.length === 0 && (
                  <li>Nothing — backup arrives before stock runs out.</li>
                )}
                {b.what_would_close_gap.map((c: string, i: number) => (
                  <li key={i}>{c}</li>
                ))}
              </ul>
            </div>
          </div>
        </Card>
      ))}
    </>
  );
}
