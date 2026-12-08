/** Approvals (Batch 13): decisions waiting for an approver, laid out as cards that work on a
 *  phone: the facts, the shortage it covers, the discussion, and big Approve / Reject buttons. */
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, ErrorBox, useLoad } from "../components";
import { useUser } from "../ctx";
import { t } from "../i18n";
import { Comments, commentCount } from "../team";
import { Skeleton, useToast } from "../ui";

type Kind = "approve" | "reject" | "verify";

function DecisionCard({ d, onDone, focus }: { d: any; onDone: () => void; focus: boolean }) {
  const toast = useToast();
  const { refresh } = useUser();
  const [act, setAct] = useState<Kind | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [talk, setTalk] = useState(focus);
  const [count, setCount] = useState<number>(d.comment_count);
  useEffect(() => {
    if (focus) setTalk(true); // a link to this decision (e.g. from a notification) opens its discussion
  }, [focus]);
  const needs = act === "reject" || act === "verify";
  const go = async () => {
    if (!act) return;
    setBusy(true);
    setErr(null);
    try {
      await api.post(`/api/decisions/${d.id}/${act}`, { note });
      toast("ok", t(act === "approve" ? "a.approved" : act === "reject" ? "a.rejected" : "a.verified", { id: d.id }));
      onDone();
      refresh();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  const im = d.impact;
  return (
    <article className={`approval ${focus ? "focus" : ""}`} id={`decision-${d.id}`} aria-label={`Decision #${d.id}`}>
      <header>
        <div>
          <div className="muted small">
            #{d.id} · {d.part_number} @ {d.plant_code}
            {d.incident_title && (
              <>
                {" · "}
                <Link to={`/incidents/${d.incident_id}`}>{d.incident_title}</Link>
              </>
            )}
          </div>
          <h3>{d.details?.label ?? d.option.replace("_", " ")}</h3>
        </div>
        <Badge value={d.status === "completed" ? t("a.done") : d.status} tone={d.status === "proposed" ? "blue" : d.status === "completed" ? "amber" : undefined} />
      </header>
      <dl className="approval-facts">
        <div>
          <dt>{t("a.cost")}</dt>
          <dd>{fmt.money(d.estimated_cost)}</dd>
        </div>
        <div>
          <dt>{t("a.qty")}</dt>
          <dd>{fmt.n(d.allocated_qty)}</dd>
        </div>
        <div>
          <dt>{t("a.owner")}</dt>
          <dd>{d.owner}</dd>
        </div>
        <div>
          <dt>{t("a.due")}</dt>
          <dd>
            {fmt.date(d.due_date)} {d.overdue && <Badge value={t("a.overdue")} tone="red" />}
          </dd>
        </div>
      </dl>
      <p className="approval-why">{d.rationale}</p>
      {d.status === "completed" && d.completion_note && <p className="small">✓ {d.completion_note}</p>}
      <p className="small muted">
        {im && im.without != null ? t("a.impact", { without: fmt.n(im.without), with: fmt.n(im.with ?? im.without) }) : t("a.noImpact")}
        {" · "}
        {t("a.by", { who: d.proposed_by })}
      </p>

      <button className="link-btn" aria-expanded={talk} onClick={() => setTalk(!talk)}>
        💬 {t("a.discuss")} ({commentCount(count)})
      </button>
      {talk && <Comments entity="decision" id={d.id} onCount={setCount} />}

      {d.can_act && (
        <div className="approval-actions">
          {act === null ? (
            d.status === "proposed" ? (
              <>
                <button className="danger big" onClick={() => setAct("reject")}>
                  {t("a.reject")}
                </button>
                <button className="primary big" onClick={() => setAct("approve")}>
                  {t("a.approve")}
                </button>
              </>
            ) : (
              <button className="primary big" onClick={() => setAct("verify")}>
                {t("a.verify")}
              </button>
            )
          ) : (
            <div className="approval-confirm">
              <textarea
                autoFocus
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder={act === "approve" ? t("a.note") : act === "reject" ? t("a.reason") : t("a.verifyNote")}
                aria-label={act === "approve" ? t("a.note") : act === "reject" ? t("a.reason") : t("a.verifyNote")}
              />
              <ErrorBox error={err} />
              <div className="approval-buttons">
                <button
                  className="big"
                  onClick={() => {
                    setAct(null);
                    setNote("");
                    setErr(null);
                  }}
                >
                  {t("c.cancel")}
                </button>
                <button className={`${act === "reject" ? "danger" : "primary"} big`} disabled={busy || (needs && !note.trim())} onClick={go}>
                  {act === "approve" ? t("a.confirmApprove") : act === "reject" ? t("a.confirmReject") : t("a.confirmVerify")}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </article>
  );
}

export default function ApprovalsPage() {
  const [sp] = useSearchParams();
  const focus = Number(sp.get("decision") ?? 0);
  const { data, error, reload } = useLoad<any>("/api/approvals");
  const listed = data ? [...data.to_approve, ...data.to_verify, ...data.mine].some((d: any) => d.id === focus) : true;
  // a link to a decision that isn't waiting on anyone (done, rejected, someone else's): show it on its own
  const linked = useLoad<any>(focus && !listed ? `/api/decisions/${focus}` : null, [focus, listed]);
  useEffect(() => {
    if (data && focus) document.getElementById(`decision-${focus}`)?.scrollIntoView({ block: "start" });
  }, [data, focus, linked.data]);
  const section = (title: string, rows: any[], canAct: boolean) =>
    rows.length > 0 && (
      <section>
        <h2>
          {title} <span className="muted">({rows.length})</span>
        </h2>
        {rows.map((d) => (
          <DecisionCard key={d.id} d={{ ...d, can_act: canAct }} onDone={reload} focus={d.id === focus} />
        ))}
      </section>
    );
  const empty = data && listed && !data.to_approve.length && !data.to_verify.length && !data.mine.length;
  return (
    <div className="approvals-page">
      <div className="page-head">
        <div>
          <h1>{t("a.title")}</h1>
          <p>{data?.can_approve === false ? t("a.leadOther") : t("a.lead")}</p>
        </div>
      </div>
      <ErrorBox error={error} />
      {!data && <Skeleton />}
      {data && (
        <>
          {linked.data && !listed && section(t("a.linked"), [linked.data], false)}
          {section(t("a.toApprove"), data.to_approve, true)}
          {section(t("a.toVerify"), data.to_verify, true)}
          {section(t("a.mine"), data.mine, false)}
          {empty && <p className="empty-note">{data.can_approve ? t("a.nothing") : t("a.nothingMine")}</p>}
        </>
      )}
    </div>
  );
}
