import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, useLoad } from "../components";
import { can, useUser } from "../ctx";
import { Empty, Help, Modal, Skeleton } from "../ui";
import { DueBadge } from "./Actions";
import { EXCEPTION_LABEL, STATUS_LABEL, STATUS_TONE } from "./Exceptions";

/** The Monday-morning view: what needs me today. */
export default function Home() {
  const { user, summary } = useUser();
  const nav = useNavigate();
  const dg = useLoad<any>(summary ? "/api/digest" : null, [summary?.counts?.exceptions]);
  const [preview, setPreview] = useState<string | null>(null);
  const openEx = (e: any) => nav(`/exceptions?item=${e.item_id}`);
  const hour = new Date().getHours();
  const hello = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  if (!summary) return <Skeleton rows={8} />;
  const c = summary.counts;
  const kpi = (v: number, label: string, to: string, tone: string, help?: string) => (
    <button className={`kpi ${v ? tone : "green"}`} onClick={() => nav(to)}>
      <span className="v">{v}</span>
      <span className="l">
        {label}
        {help && <Help text={help} />}
      </span>
    </button>
  );
  const isApprover = can(user, "approver");
  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="greeting">
            {hello}, {user!.display_name.split(" ")[0]}
          </h1>
          <p>
            {fmt.date(summary.today)} · {c.mine ? `${c.mine} item${c.mine > 1 ? "s" : ""} assigned to you` : "nothing assigned to you"}
            {c.mine_high ? `, ${c.mine_high} high severity` : ""}
          </p>
        </div>
        {can(user, "analyst") && (
          <button className="primary" onClick={() => nav("/incidents?new=1")}>
            + Record an outage
          </button>
        )}
      </div>

      {dg.data && <SinceYesterday d={dg.data} onOpen={openEx} onPreview={async () => setPreview(await api.get<string>("/api/digest/preview"))} />}

      <div className="kpis">
        {kpi(c.mine, "My open exceptions", `/exceptions?owner=${user!.username}`, "amber")}
        {kpi(c.sla_breached, "Past response target", "/exceptions?late=1", "red", "Open items nobody has acknowledged within the target: 24 h for high severity, 72 h for medium.")}
        {kpi(c.high, "High-severity exceptions", "/exceptions?severity=high", "red")}
        {kpi(c.shortages, "Projected shortages (28 d)", "/exceptions?type=projected_shortage", "red", "Part/plant pairs whose current plan runs short within 28 days.")}
        {kpi(c.moved, "Shortage dates moved", "/exceptions?moved=1", "amber", "A PO or demand change since the last import moved the first shortage date.")}
        {kpi(c.backup_gaps, "Backup gaps (crit. A)", "/readiness", "red", "Critical parts whose backup could not deliver before stock runs out if the primary stopped today.")}
        {kpi(c.open_incidents, "Open incidents", "/incidents", "amber")}
        {kpi(c.decisions_awaiting_me, isApprover ? "Decisions to approve / verify" : "My approved actions to complete", "/decisions", "red")}
        {kpi(c.my_overdue_actions, "My overdue supplier actions", "/actions", "red", "Follow-ups on suppliers you own: certificate renewals, reassessments and manual actions past their due date.")}
      </div>

      <div className="grid2">
        <Card title="Assigned to me" actions={<a onClick={() => nav(`/exceptions?owner=${user!.username}`)}>See all →</a>}>
          {summary.my_exceptions.length === 0 ? (
            <Empty icon="✓" title="You're clear">
              No exceptions are assigned to you right now.
            </Empty>
          ) : (
            summary.my_exceptions.map((e: any) => <ExRow key={e.id} e={e} onClick={() => openEx(e)} />)
          )}
        </Card>
        <Card title={isApprover ? "Waiting for your approval or closure check" : "Approved actions you own"} actions={<a onClick={() => nav("/decisions")}>Decisions →</a>}>
          {summary.decisions_awaiting_me.length === 0 ? (
            <Empty icon="✓" title="Nothing waiting on you" />
          ) : (
            summary.decisions_awaiting_me.map((d: any) => (
              <div key={d.id} className="list-item" onClick={() => nav(d.incident_id ? `/incidents/${d.incident_id}` : "/decisions")}>
                <Badge value={d.status} />
                <div style={{ flex: 1 }}>
                  <strong>
                    #{d.id} {d.option.replace("_", " ")} — {d.part_number} @ {d.plant_code}
                  </strong>
                  <div className="muted small">
                    {fmt.n(d.allocated_qty)} units · {fmt.money(d.estimated_cost)} · owner {d.owner} · due {fmt.date(d.due_date)}
                  </div>
                </div>
                {d.overdue && <Badge value="overdue" tone="red" />}
              </div>
            ))
          )}
        </Card>
      </div>

      {summary.my_actions.length > 0 && (
        <Card title={`My supplier actions (${c.my_actions} open)`} actions={<a onClick={() => nav("/actions")}>All actions →</a>}>
          {summary.my_actions.map((a: any) => (
            <div key={a.id} className="list-item" onClick={() => nav(`/suppliers/${a.supplier_id}`)}>
              <Badge value={a.source === "manual" ? "manual" : "auto"} tone={a.source === "manual" ? "gray" : "blue"} />
              <div style={{ flex: 1 }}>
                <strong>{a.title}</strong>
                <div className="muted small">
                  {a.supplier_name} · due {fmt.date(a.due_date)}
                </div>
              </div>
              <DueBadge a={a} />
            </div>
          ))}
        </Card>
      )}

      <div className="grid2">
        <Card title="Most urgent across all plants" actions={<a onClick={() => nav("/exceptions?severity=high")}>All high →</a>}>
          {summary.top_exceptions.map((e: any) => (
            <ExRow key={e.id} e={e} onClick={() => openEx(e)} />
          ))}
        </Card>
        <Card title="Open incidents" actions={<a onClick={() => nav("/incidents")}>Incidents →</a>}>
          {summary.open_incidents.length === 0 ? (
            <Empty icon="☀" title="No open incidents">
              When a supplier site goes down, record it here to see impact and compare responses.
            </Empty>
          ) : (
            summary.open_incidents.map((i: any) => (
              <div key={i.id} className="list-item" onClick={() => nav(`/incidents/${i.id}`)}>
                <Badge value={i.status} />
                <div>
                  <strong>{i.title}</strong>
                  <div className="muted small">
                    {i.site_code} · since {fmt.date(i.start_date)} · restart {i.expected_restart_date ? fmt.date(i.expected_restart_date) : "unknown"}
                  </div>
                </div>
              </div>
            ))
          )}
        </Card>
      </div>
      {preview && (
        <Modal title="Your morning email (preview)" width={760} onClose={() => setPreview(null)}>
          <p className="muted small" style={{ marginTop: 0 }}>
            <code>make digest</code> writes this for every analyst and approver to <code>backend/outbox/</code>, ready to send through your mail relay.
          </p>
          <iframe title="Morning email preview" className="digest-frame" srcDoc={preview} sandbox="" />
        </Modal>
      )}
    </>
  );
}

function SinceYesterday({ d, onOpen, onPreview }: { d: any; onOpen: (e: any) => void; onPreview: () => void }) {
  const c = d.counts;
  const col = (title: string, items: any[], tone: string, empty: string) => (
    <div className="sy-col">
      <div className={`sy-head ${items.length ? tone : ""}`}>
        <span className="sy-n">{items.length}</span> {title}
      </div>
      {items.length === 0 ? (
        <div className="muted small">{empty}</div>
      ) : (
        items.slice(0, 4).map((e: any) => (
          <div key={e.id} className="sy-item" onClick={() => onOpen(e)}>
            <Badge value={e.severity} /> <strong>{e.part_number}</strong> <span className="muted">@ {e.plant_code}</span>
            <div className="small">{e.title}</div>
          </div>
        ))
      )}
      {items.length > 4 && <div className="muted small">+ {items.length - 4} more</div>}
    </div>
  );
  return (
    <Card
      title="Since yesterday"
      actions={
        <button className="link-btn" onClick={onPreview}>
          ✉ Preview my morning email
        </button>
      }
    >
      <div className="sy">
        {col("got worse", d.worsened, "red", "Nothing got worse.")}
        {col("new", d.new, "amber", "No new exceptions.")}
        {col("came back", d.back, "amber", "Nothing came back from snooze.")}
        {col("cleared", d.cleared, "green", "Nothing cleared.")}
      </div>
      {c.overdue > 0 && (
        <p className="small" style={{ marginBottom: 0 }}>
          <span className="sla-late">⏱ {fmt.plural(c.overdue, "item")} past response target</span>
        </p>
      )}
    </Card>
  );
}

function ExRow({ e, onClick }: { e: any; onClick: () => void }) {
  return (
    <div className="list-item" onClick={onClick}>
      <Badge value={e.severity} />
      <div style={{ flex: 1 }}>
        {e.is_new && <span className="new-tag">NEW</span>}
        <strong>
          {e.part_number} @ {e.plant_code}
        </strong>{" "}
        {e.status !== "open" && <Badge value={STATUS_LABEL[e.status]} tone={STATUS_TONE[e.status]} />}{" "}
        <span className="muted small">{EXCEPTION_LABEL[e.type] ?? e.type}</span>
        <div className="small">{e.title}</div>
      </div>
      <span className="muted small" style={{ whiteSpace: "nowrap" }}>
        {fmt.date(e.key_date)}
      </span>
    </div>
  );
}
