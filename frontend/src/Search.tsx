import React, { useEffect, useMemo, useState } from "react";
import { api, qs } from "./api";
import type { IncidentOut, SupplierRow } from "./types";
import { useDebounced } from "./ui";

type Hit = { kind: string; label: string; sub: string; to: string };

/** ⌘K palette: jump to any part (per plant), supplier, site, incident or page. */
export default function SearchPalette({ meta, onClose, onGo }: { meta: any; onClose: () => void; onGo: (to: string) => void }) {
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const [suppliers, setSuppliers] = useState<SupplierRow[]>([]);
  const [incidents, setIncidents] = useState<IncidentOut[]>([]);
  useEffect(() => {
    api.get<SupplierRow[]>("/api/suppliers").then(setSuppliers).catch(() => {});
  }, []);
  // Incidents grow without bound, so the server searches them (suppliers are master data, loaded once).
  const dq = useDebounced(q, 200);
  useEffect(() => {
    if (!dq.trim()) return setIncidents([]);
    let live = true;
    api
      .get<{ items: IncidentOut[] }>(`/api/incidents${qs({ q: dq, limit: 6 })}`)
      .then((r) => live && setIncidents(r.items))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [dq]);

  const all: Hit[] = useMemo(() => {
    const hits: Hit[] = [];
    for (const p of meta.parts)
      for (const pl of meta.plants)
        hits.push({ kind: "Part", label: `${p.part_number} @ ${pl.code}`, sub: `${p.description} · crit. ${p.criticality}`, to: `/parts/${p.id}?plant=${pl.id}` });
    for (const s of suppliers) hits.push({ kind: "Supplier", label: s.name, sub: `${s.code} · ${s.sites.join(", ")}`, to: `/suppliers/${s.id}` });
    for (const s of meta.sites) hits.push({ kind: "Site", label: `${s.code} — ${s.name}`, sub: `${s.supplier} · ${s.city}`, to: `/suppliers/${s.supplier_id}` });
    for (const i of incidents) hits.push({ kind: "Incident", label: i.title, sub: `#${i.id} · ${i.site_code} · ${i.status}`, to: `/incidents/${i.id}` });
    const pages: [string, string][] = [
      ["My day", "/home"],
      ["Assistant (ask in plain English, likely-late POs)", "/assistant"],
      ["Daily Exceptions", "/exceptions"],
      ["Record an outage", "/incidents"],
      ["Decisions", "/decisions"],
      ["Backup Readiness", "/readiness"],
      ["Supply chain map", "/map"],
      ["Single points of failure", "/single-points"],
      ["Containment (suspect lots)", "/containments"],
      ["Corrective actions (SCAR / 8D)", "/corrective-actions"],
      ["Outside signals (alerts, credit, country, commodities)", "/signals"],
      ["Planning ahead (stress tests, safety stock, dual sourcing, replay)", "/planning"],
      ["Supplier responses (portal answers, chasing, surveys)", "/supplier-responses"],
      ["Leadership (revenue at risk, monthly report, decision outcomes)", "/leadership"],
      ["Approvals (decisions to approve, on your phone too)", "/approvals"],
      ["Import data", "/imports"],
      ["Integrations (ERP connections, scheduled imports, API keys)", "/integrations"],
      ["Assessments", "/assessments"],
      ["Supplier Actions", "/actions"],
      ["Audit Log", "/audit"],
    ];
    for (const [label, to] of pages) hits.push({ kind: "Page", label, sub: "", to });
    return hits;
  }, [meta, suppliers, incidents]);

  const results = useMemo(() => {
    const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
    // Incidents were already matched by the server (title, notes, site, supplier), so keep them as they are.
    const r = terms.length
      ? all.filter((h) => h.kind === "Incident" || terms.every((t) => `${h.kind} ${h.label} ${h.sub}`.toLowerCase().includes(t)))
      : all.filter((h) => h.kind === "Page");
    // a question (several words, or ending in "?") can go to the assistant
    const words = q.trim().split(/\s+/).filter(Boolean);
    const ask: Hit[] = q.trim().endsWith("?") || words.length >= 3
      ? [{ kind: "Ask", label: `Ask: "${q.trim()}"`, sub: "plain-English answer from your data", to: `/assistant?q=${encodeURIComponent(q.trim())}` }]
      : [];
    return [...(q.trim().endsWith("?") ? ask : []), ...r.slice(0, 12), ...(q.trim().endsWith("?") ? [] : ask)].slice(0, 13);
  }, [q, all]);
  useEffect(() => setActive(0), [q]);

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => Math.min(a + 1, results.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter" && results[active]) {
      e.preventDefault(); // or the same keypress submits a form on the page it opens
      onGo(results[active].to);
    }
    else if (e.key === "Escape") onClose();
  };

  return (
    <div className="overlay" onMouseDown={onClose}>
      <div className="modal palette" onMouseDown={(e) => e.stopPropagation()} role="dialog" aria-label="Search">
        <input autoFocus placeholder="Search parts, suppliers, sites, incidents…" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={onKey} aria-label="Search" />
        <ul>
          {results.length === 0 && <li className="muted">No matches</li>}
          {results.map((h, i) => (
            <li key={h.kind + h.to + h.label} className={i === active ? "active" : ""} onMouseEnter={() => setActive(i)} onClick={() => onGo(h.to)}>
              <span>
                <strong>{h.label}</strong> <span className="muted small">{h.sub}</span>
              </span>
              <span className="kind">{h.kind}</span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
