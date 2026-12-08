/** Assistant (Batch 14): ask in plain English, and the likely-late PO predictions. Answers are
 *  worked out by the app from its own records with fixed rules; nothing leaves the server. */
import { FormEvent, useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, fmt } from "../api";
import { Badge, Card, ErrorBox, useLoad } from "../components";
import { t } from "../i18n";
import { Chips, Skeleton } from "../ui";

type Answer = any;
// a question from the address is asked once, even when React runs the effect twice in development
let lastAuto: { q: string; at: number } | null = null;

function cell(v: any, type?: string) {
  if (v === null || v === undefined || v === "") return <span className="muted">—</span>;
  if (type === "date") return fmt.date(v);
  if (type === "number") return fmt.n(v, 1);
  if (type === "pct") return `${Math.round(v * 100)}%`;
  return String(v);
}

function AnswerCard({ a, onAsk }: { a: Answer; onAsk: (q: string) => void }) {
  const nav = useNavigate();
  return (
    <article className="ai-reply" aria-label={`Answer: ${a.question}`}>
      <div className="ai-q">
        <span className="muted small">{t("ai.youAsked")}</span> {a.question}
      </div>
      {a.understood?.length > 0 && (
        <div className="ai-chips">
          {a.understood.map((u: string) => (
            <span key={u} className="site-pill">
              {u}
            </span>
          ))}
        </div>
      )}
      <p className="ai-answer">{a.answer}</p>
      {a.rows?.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                {a.columns.map((c: any) => (
                  <th key={c.key} className={c.type === "number" || c.type === "pct" ? "num" : ""}>
                    {c.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {a.rows.map((r: any, i: number) => (
                <tr key={i} className={r.link ? "clickable" : ""} onClick={() => r.link && nav(r.link)}>
                  {a.columns.map((c: any) => (
                    <td
                      key={c.key}
                      className={
                        c.type === "number" || c.type === "pct"
                          ? "num"
                          : c.key.endsWith("text")
                            ? "small"
                            : c.key.endsWith("_code") || c.key === "part_number" || c.key === "ref" || c.type === "date"
                              ? "nowrap"
                              : ""
                      }
                    >
                      {cell(r[c.key], c.type)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(a.links?.length > 0 || a.suggestions?.length > 0) && (
        <div className="ai-chips">
          {a.links?.map((l: any) => (
            <Link key={l.to} className="small-btn" to={l.to}>
              {l.label} →
            </Link>
          ))}
          {a.suggestions?.map((s: string) => (
            <button key={s} className="chip-q" onClick={() => onAsk(s)}>
              {s}
            </button>
          ))}
        </div>
      )}
      <p className="muted small">{a.note}</p>
    </article>
  );
}

function Ask() {
  const [sp, setSp] = useSearchParams();
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [history, setHistory] = useState<Answer[]>([]);
  const { data: examples } = useLoad<string[]>("/api/assist/examples");
  const ask = async (question: string) => {
    const text = question.trim();
    if (!text) return;
    setBusy(true);
    setErr(null);
    setQ(text);
    try {
      const a = await api.post<Answer>("/api/assist/ask", { question: text });
      setHistory((h) => [a, ...h].slice(0, 10));
      setQ("");
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  // a question passed in the address (from search or another page) is asked once
  useEffect(() => {
    const first = sp.get("q");
    if (first) {
      if (!lastAuto || lastAuto.q !== first || Date.now() - lastAuto.at > 3000) ask(first);
      lastAuto = { q: first, at: Date.now() };
      const n = new URLSearchParams(sp);
      n.delete("q");
      setSp(n, { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sp]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    ask(q);
  };
  return (
    <>
      <form className="ai-ask" onSubmit={submit}>
        <input
          autoFocus
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder={t("ai.placeholder")}
          aria-label={t("ai.placeholder")}
          maxLength={300}
        />
        <button className="primary" disabled={busy || !q.trim()}>
          {busy ? "…" : t("ai.ask")}
        </button>
      </form>
      {history.length === 0 && examples && (
        <div className="ai-chips">
          <span className="muted small">{t("ai.try")}</span>
          {examples.map((s) => (
            <button key={s} className="chip-q" onClick={() => ask(s)}>
              {s}
            </button>
          ))}
        </div>
      )}
      <ErrorBox error={err} />
      {busy && history.length === 0 && <Skeleton rows={3} />}
      {history.map((a, i) => (
        <AnswerCard key={history.length - i} a={a} onAsk={ask} />
      ))}
    </>
  );
}

function LatePos() {
  const [band, setBand] = useState("risk");
  const { data, error } = useLoad<any>("/api/assist/late-pos");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Skeleton rows={6} />;
  const rows = data.items.filter((x: any) => (band === "risk" ? x.band !== "low" : band === "all" ? true : x.band === band));
  return (
    <>
      <div className="filters">
        <Chips
          value={band}
          onChange={setBand}
          options={[
            { value: "risk", label: t("ai.atRisk"), count: data.counts.high + data.counts.medium },
            { value: "high", label: t("ai.high"), count: data.counts.high, tone: "red" },
            { value: "medium", label: t("ai.medium"), count: data.counts.medium },
            { value: "all", label: t("ai.all"), count: data.items.length },
          ]}
        />
      </div>
      <div className="table-wrap">
        <table aria-label="Likely late PO lines">
          <thead>
            <tr>
              <th>PO line</th>
              <th>Part @ plant</th>
              <th>Supplier site</th>
              <th>Due</th>
              <th className="num">{t("ai.chance")}</th>
              <th>{t("ai.why")}</th>
              <th>{t("ai.ifLate")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={7} className="muted">
                  {t("ai.noneLate")}
                </td>
              </tr>
            )}
            {rows.map((x: any) => (
              <tr key={x.po_line_id}>
                <td>
                  <strong>{x.ref}</strong>
                  <div className="muted small">
                    {fmt.n(x.qty)} {x.uom} · {x.buyer || "—"}
                  </div>
                </td>
                <td>
                  <Link to={x.link}>
                    {x.part_number} @ {x.plant_code}
                  </Link>
                </td>
                <td>
                  {x.site_code}
                  <div className="muted small">{x.supplier}</div>
                </td>
                <td>
                  {fmt.date(x.commit_date)}
                  {x.status === "overdue" && <Badge value={t("a.overdue")} tone="red" />}
                  {x.in_transit && <Badge value="in transit" tone="blue" />}
                  {!x.confirmed && !x.in_transit && <Badge value="unconfirmed" tone="amber" />}
                </td>
                <td className="num">
                  <Badge value={`${Math.round(x.probability * 100)}%`} tone={x.band === "high" ? "red" : x.band === "medium" ? "amber" : "gray"} />
                  <div className="muted small">
                    {x.status === "overdue" ? "" : t("ai.typical", { n: x.expected_delay_days })}
                  </div>
                </td>
                <td className="small">
                  {x.reasons.map((r: string) => (
                    <div key={r}>{r}</div>
                  ))}
                </td>
                <td className="small">{x.effect ? x.effect.text : <span className="muted">—</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="note">
        <strong>{t("ai.howGood")}</strong> {data.backtest.text}
        <br />
        <span className="muted">{data.method}</span>
      </p>
    </>
  );
}

export default function AssistantPage() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") === "late" ? "late" : "ask";
  return (
    <>
      <div className="page-head">
        <div>
          <h1>{t("ai.title")}</h1>
          <p>{t("ai.lead")}</p>
        </div>
      </div>
      <div className="tabs" role="tablist">
        {(["ask", "late"] as const).map((k) => (
          <button
            key={k}
            role="tab"
            aria-selected={tab === k}
            className={tab === k ? "active" : ""}
            onClick={() => {
              const n = new URLSearchParams(sp);
              if (k === "ask") n.delete("tab");
              else n.set("tab", k);
              setSp(n, { replace: true });
            }}
          >
            {k === "ask" ? t("ai.tabAsk") : t("ai.tabLate")}
          </button>
        ))}
      </div>
      {tab === "ask" ? (
        <Card>
          <Ask />
        </Card>
      ) : (
        <Card>
          <LatePos />
        </Card>
      )}
    </>
  );
}
