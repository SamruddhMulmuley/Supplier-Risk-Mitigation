/** AI assistance (Batch 14): the incident summary for leadership and the suggested response.
 *  Both are worked out by the app from its own records; nothing is sent to an outside service. */
import { useState } from "react";
import { api, fmt } from "./api";
import { Badge, Card, ErrorBox, useLoad } from "./components";
import { can, useUser } from "./ctx";
import { t } from "./i18n";
import { Skeleton, useToast } from "./ui";

export function AiTag() {
  return (
    <span className="ai-tag" title={t("ai.how")}>
      ✦ {t("ai.tag")}
    </span>
  );
}

/** Copy text to the clipboard; falls back to a hidden textarea where the API is not allowed. */
export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
}

export function IncidentBrief({ id, version }: { id: number; version: string }) {
  const toast = useToast();
  const [open, setOpen] = useState(true);
  const { data, error } = useLoad<any>(`/api/incidents/${id}/summary`, [version]);
  return (
    <Card
      title={
        <>
          {t("ai.summary")} <AiTag />
        </>
      }
      actions={
        <div className="btn-row">
          {data && (
            <button
              className="small-btn"
              onClick={async () => {
                await copyText(data.text);
                toast("ok", t("ai.copied"));
              }}
            >
              {t("ai.copy")}
            </button>
          )}
          <button className="link-btn" aria-expanded={open} onClick={() => setOpen(!open)}>
            {open ? t("ai.hide") : t("ai.show")}
          </button>
        </div>
      }
    >
      <ErrorBox error={error} />
      {!data && !error && <Skeleton rows={3} />}
      {data && open && (
        <div className="ai-brief" aria-label="Incident summary">
          <p className="ai-headline">{data.headline}</p>
          {data.sections.map((s: any) => (
            <p key={s.key}>
              <strong>{s.title}.</strong> {s.text}
            </p>
          ))}
          <p className="muted small">{data.basis}</p>
        </div>
      )}
    </Card>
  );
}

export function SuggestedResponse({ inc, sel, onSaved }: { inc: any; sel: any; onSaved: (sc: any) => void }) {
  const { user } = useUser();
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const [more, setMore] = useState(false);
  const url = `/api/incidents/${inc.id}/suggest?part_id=${sel.part_id}&plant_id=${sel.plant_id}`;
  const { data, error } = useLoad<any>(url, [inc.scenarios.length]);
  const save = async (o: any) => {
    setBusy(o.key);
    try {
      const sc = await api.post<any>(`/api/incidents/${inc.id}/scenarios`, { part_id: sel.part_id, plant_id: sel.plant_id, ...o.request });
      toast("ok", t("ai.saved", { id: sc.id }));
      onSaved(sc);
    } catch (e: any) {
      toast("error", e.message);
    } finally {
      setBusy(null);
    }
  };
  const opts: any[] = data?.options ?? [];
  const shown = more ? opts : opts.slice(0, 3);
  return (
    <Card
      title={
        <>
          {t("ai.suggest")} · {sel.part_number} @ {sel.plant_code} <AiTag />
        </>
      }
    >
      <ErrorBox error={error} />
      {!data && !error && <Skeleton rows={3} />}
      {data && (
        <div aria-label="Suggested response">
          <p className="ai-answer">{data.text}</p>
          {opts.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t("ai.option")}</th>
                    <th className="num">{t("ai.covers")}</th>
                    <th className="num">{t("ai.left")}</th>
                    <th className="num">{t("ai.cost")}</th>
                    {data.rate_per_unit_day != null && <th className="num">{t("ai.allIn")}</th>}
                    <th>{t("ai.check")}</th>
                    {can(user, "analyst") && <th />}
                  </tr>
                </thead>
                <tbody>
                  {shown.map((o) => (
                    <tr key={o.key} className={o.best ? "ai-best" : o.moves_shortage ? "ai-moved" : ""}>
                      <td>
                        {o.best && <Badge value={t("ai.best")} tone="green" />} {o.label}
                        {o.moves_shortage && <div className="small red-text">{o.moves_shortage}</div>}
                      </td>
                      <td className="num">
                        <div className="cover-bar" aria-hidden>
                          <span style={{ width: `${Math.min(o.coverage_pct, 100)}%` }} />
                        </div>
                        {o.coverage_pct}%
                      </td>
                      <td className="num">{fmt.n(o.remaining_peak)}</td>
                      <td className="num">{fmt.money(o.response_cost)}</td>
                      {data.rate_per_unit_day != null && <td className="num">{fmt.money(o.total_cost)}</td>}
                      <td className="small">{o.risks.length ? o.risks.slice(0, 2).join(" · ") : <span className="muted">—</span>}</td>
                      {can(user, "analyst") && (
                        <td>
                          <button className={o.best ? "primary small-btn" : "small-btn"} disabled={!!busy} onClick={() => save(o)}>
                            {busy === o.key ? "…" : t("ai.save")}
                          </button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
              {opts.length > 3 && (
                <button className="link-btn" onClick={() => setMore(!more)}>
                  {more ? t("ai.fewer") : t("ai.more", { n: opts.length - 3 })}
                </button>
              )}
            </div>
          )}
          {data.left_out?.length > 0 && <p className="muted small">{t("ai.leftOut")}: {data.left_out.join("; ")}</p>}
          {data.basis && (
            <p className="muted small">
              {t("ai.rankedBy")}: {data.basis}. {t("ai.noOutside")}
            </p>
          )}
        </div>
      )}
    </Card>
  );
}
