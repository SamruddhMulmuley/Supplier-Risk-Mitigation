// Interaction kit: toasts, modal, drawer, help tips, sortable tables, chips, skeletons.
import { ReactNode, createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

/* ---------------------------------------------------------------- toasts */
type Toast = { id: number; kind: "ok" | "error" | "info"; text: ReactNode };
const ToastCtx = createContext<(kind: Toast["kind"], text: ReactNode) => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const push = useCallback((kind: Toast["kind"], text: ReactNode) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, kind, text }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "error" ? 7000 : 4000);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`} onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))}>
            <span className="toast-icon">{t.kind === "ok" ? "✓" : t.kind === "error" ? "!" : "i"}</span>
            <span>{t.text}</span>
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

/* ---------------------------------------------------------------- modal & drawer */
// Escape closes only the top-most layer (a modal opened from a drawer closes alone).
const escStack: { current: () => void }[] = [];
if (typeof window !== "undefined") {
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && escStack.length) escStack[escStack.length - 1].current();
  });
}

function useEsc(onClose: () => void) {
  const ref = useRef(onClose);
  ref.current = onClose;
  useEffect(() => {
    escStack.push(ref);
    return () => {
      const i = escStack.lastIndexOf(ref);
      if (i >= 0) escStack.splice(i, 1);
    };
  }, []);
}

export function Modal({ title, children, footer, onClose, width = 520 }: { title: ReactNode; children: ReactNode; footer?: ReactNode; onClose: () => void; width?: number }) {
  useEsc(onClose);
  return (
    <div className="overlay" onMouseDown={onClose}>
      <div className="modal" style={{ width }} role="dialog" aria-modal="true" onMouseDown={(e) => e.stopPropagation()}>
        <header>
          <h3>{title}</h3>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            ×
          </button>
        </header>
        <div className="modal-body">{children}</div>
        {footer && <footer>{footer}</footer>}
      </div>
    </div>
  );
}

export function Drawer({ title, children, onClose }: { title: ReactNode; children: ReactNode; onClose: () => void }) {
  useEsc(onClose);
  return (
    <div className="overlay drawer-overlay" onMouseDown={onClose}>
      <div className="drawer" role="dialog" aria-modal="true" onMouseDown={(e) => e.stopPropagation()}>
        <header>
          <h3>{title}</h3>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            ×
          </button>
        </header>
        <div className="drawer-body">{children}</div>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- help tips */
export const GLOSSARY: Record<string, string> = {
  backlog: "Demand that could not be met and is carried forward. Later receipts pay it down first. The ending backlog is the value on the last day, never a sum of daily shortfalls.",
  firstShortage: "The first day the plant's net position goes below zero, i.e. it cannot cover that day's demand.",
  usable: "Stock that can be consumed now. Quarantined stock and receipts still in inspection are excluded.",
  usableDate: "Dock date + the plant's inspection days. A delivery after the plant's daily cutoff counts the next day.",
  confidence: "High: inputs confirmed. Medium: some inputs stale or assumed. Low: a key input (stock, demand, lead time) is unknown.",
  uncovered: "Days between running out of stock and the first usable receipt from the backup.",
  tts: "Time-to-Survive: how many days the plant keeps building on its stock and other receipts if the primary supplier stops today.",
  ttr: "Time-to-Recover: how many days until supply is back, here the backup's first usable receipt (activation, tooling, production, shipping and inspection).",
  pool: "Capacity at a supplier site that several plants share. Approved decisions consume it, so it can only be allocated once.",
  otd: "On-time delivery: receipt lines received on or before the ORIGINAL commitment date ÷ receipt lines received in the window.",
  dpm: "Defects per million: defective units found at inspection ÷ units inspected × 1,000,000.",
  restart: "Site restart is when the supplier resumes production. The first usable receipt comes later: + production + transit + inspection.",
  premium: "Extra price per unit over the standard price. Freight is shown separately.",
  partial: "A partial outage: the site still ships this share of every open PO line until it restarts. 0% = fully down.",
  shortageCost: "What one unit short costs per day it is outstanding (line stoppage, overtime, premium freight, penalties). Every option is costed as response cost + backlog unit-days × this rate.",
  plan: "Responses together: alternates on the same capacity pool share what is left of it, in the order listed. A transfer, expedite or lot release adds its quantity on its own date.",
  moq: "Minimum order quantity and order multiple: the order is rounded up to them, so you may receive more than you asked for.",
  calendar: "Supplier shutdowns (holidays, maintenance): closed days don't count towards production and nothing ships on them.",
  suggestedRisk: "Weighted average of the 7 dimension scores (operational, quality and continuity count 1.5×): below 2 low, below 3 medium, below 3.75 high, otherwise critical. Any dimension scored 5 makes it at least high; two or more make it critical. A different final risk needs a written reason.",
  review: "Reassess at least every 90 days for critical risk, 180 for high, 365 for medium and 730 for low. An action is opened 30 days before the date.",
  otdRequest: "On time against the date the buyer requested, not the date the supplier committed to. The gap between the two shows how often the supplier's promises already miss the business need.",
  tolerance: "The buyer's window around the date: a receipt is on time if it arrives no more than the early limit before and the late limit after. No early limit = arriving early is always fine.",
  autoAction: "Created automatically: certificates expiring within 60 days, reassessments due within 30 days, and suppliers of A-critical parts that were never assessed. Closed automatically when the condition goes away.",
  downstream: "Products built at this plant that use the part (bill of materials), who buys them, and how many days the usable stock lasts. A shortage is shared between products in proportion to how much of the part each uses; finished units short = part units ÷ quantity per product.",
  verified: "Verified inputs were confirmed with the supplier; assumed ones are planning estimates.",
};

export function Help({ term, text }: { term?: keyof typeof GLOSSARY | string; text?: string }) {
  const [open, setOpen] = useState(false);
  const body = text ?? (term ? GLOSSARY[term] : "");
  return (
    <span className="help" onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} tabIndex={0} aria-label={body}>
      ?{open && <span className="help-pop">{body}</span>}
    </span>
  );
}

/* ---------------------------------------------------------------- sorting */
export function useSort<T>(rows: T[], initial?: { key: string; dir?: 1 | -1 }, getters: Record<string, (r: T) => any> = {}) {
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 } | null>(initial ? { key: initial.key, dir: initial.dir ?? 1 } : null);
  const sorted = useMemo(() => {
    if (!sort) return rows;
    const get = getters[sort.key] ?? ((r: any) => r[sort.key]);
    return [...rows].sort((a, b) => {
      const x = get(a);
      const y = get(b);
      if (x === y) return 0;
      if (x === null || x === undefined) return 1;
      if (y === null || y === undefined) return -1;
      return (x > y ? 1 : -1) * sort.dir;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, sort]);
  const th = (key: string, label: ReactNode, cls = "") => (
    <th className={`sortable ${cls}`} onClick={() => setSort((s) => (s?.key === key ? { key, dir: (s.dir * -1) as 1 | -1 } : { key, dir: 1 }))} aria-sort={sort?.key === key ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
      {label}
      <span className="sort-ind">{sort?.key === key ? (sort.dir === 1 ? "▲" : "▼") : "↕"}</span>
    </th>
  );
  return { sorted, th };
}

/* ---------------------------------------------------------------- chips, skeletons, empty */
export function Chips({ options, value, onChange }: { options: { value: string; label: ReactNode; count?: number; tone?: string }[]; value: string; onChange: (v: string) => void }) {
  return (
    <div className="chips" role="tablist">
      {options.map((o) => (
        <button key={o.value} role="tab" aria-selected={value === o.value} className={`chip ${value === o.value ? "on" : ""} ${o.tone ?? ""}`} onClick={() => onChange(value === o.value && o.value !== "" ? "" : o.value)}>
          {o.label}
          {o.count !== undefined && <span className="chip-count">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function Skeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div className="skeleton" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="sk-line" style={{ width: `${90 - (i % 3) * 15}%` }} />
      ))}
    </div>
  );
}

export function Empty({ icon = "○", title, children }: { icon?: string; title: ReactNode; children?: ReactNode }) {
  return (
    <div className="empty">
      <div className="empty-icon">{icon}</div>
      <strong>{title}</strong>
      {children && <div className="muted">{children}</div>}
    </div>
  );
}

/* ---------------------------------------------------------------- paging & search */
/** "41–60 of 213" with previous / next. Hidden when everything fits on one page. */
export function Pager({ total, limit, offset, onChange }: { total: number; limit: number; offset: number; onChange: (offset: number) => void }) {
  if (total <= limit && offset === 0) return total > 0 ? <div className="pager muted small">{total} shown</div> : null;
  const last = Math.min(offset + limit, total);
  return (
    <nav className="pager" aria-label="Pages">
      <span className="muted small">
        {total === 0 ? 0 : offset + 1}–{last} of {total}
      </span>
      <button className="small-btn" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))} aria-label="Previous page">
        ‹ Prev
      </button>
      <button className="small-btn" disabled={last >= total} onClick={() => onChange(offset + limit)} aria-label="Next page">
        Next ›
      </button>
    </nav>
  );
}

/** Search box that reports its value after typing pauses. */
export function SearchBox({ value, onChange, placeholder, label }: { value: string; onChange: (v: string) => void; placeholder: string; label: string }) {
  const [text, setText] = useState(value);
  const debounced = useDebounced(text, 300);
  useEffect(() => {
    if (debounced !== value) onChange(debounced);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);
  return (
    <span className="search-box">
      <input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder={placeholder} aria-label={label} />
      {text && (
        <button className="icon-btn" onClick={() => { setText(""); onChange(""); }} aria-label="Clear search">
          ×
        </button>
      )}
    </span>
  );
}

/* ---------------------------------------------------------------- debounce */
export function useDebounced<T>(value: T, ms = 350): T {
  const [v, setV] = useState(value);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}
