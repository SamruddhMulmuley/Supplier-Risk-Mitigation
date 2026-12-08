// Export any table on screen to Excel. One button, drawn by the shell, follows the table under the
// pointer (or holding keyboard focus) and sends the rows as shown to /api/export/xlsx, which writes
// the .xlsx file and records the export in the audit log. Pages need no changes; a table can opt
// out with data-no-export.
import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { download } from "./api";
import { useToast } from "./ui";

type ColType = "text" | "number" | "money" | "percent" | "date";
type Cell = string | number | null;

const EMPTY = new Set(["", "—", "-", "–"]);
const MONEY = /^[-−]?\$[\d,]*\.?\d+[kM]?$/;
const NUMBER = /^-?[\d,]*\.?\d+$/;
const PERCENT = /^-?[\d,]*\.?\d+\s?%$/;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

// What a cell shows, read the way a person would: form fields by their value, an exact
// data-value when the page gives one (e.g. "$1.63M" on screen, 1632000 in the file), and text
// pieces joined by spaces. Buttons, help marks and grey sub-lines ("in 3 days") are left out.
function cellText(td: HTMLElement): string {
  const exact = td.getAttribute("data-value");
  if (exact !== null) return exact;
  const field = td.querySelector("input, select, textarea") as HTMLInputElement | null;
  if (field && field.type !== "checkbox" && field.type !== "button") return field.value;
  const copy = td.cloneNode(true) as HTMLElement;
  copy.querySelectorAll("button, svg, .help, .no-export, [aria-hidden='true'], div.small, div.muted").forEach((n) => n.remove());
  const parts: string[] = [];
  const walk = document.createTreeWalker(copy, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) parts.push(walk.currentNode.textContent ?? "");
  return parts.join(" ").replace(/\s+/g, " ").trim();
}

function columnType(values: string[]): ColType {
  const vals = values.filter((v) => !EMPTY.has(v));
  if (!vals.length) return "text";
  if (vals.every((v) => MONEY.test(v))) return "money";
  if (vals.every((v) => PERCENT.test(v))) return "percent";
  if (vals.every((v) => NUMBER.test(v))) return "number";
  if (vals.every((v) => ISO_DATE.test(v))) return "date";
  return "text";
}

function toValue(v: string, t: ColType): Cell {
  if (EMPTY.has(v)) return null;
  if (t === "money") {
    const m = v.replace(/[$,\s]/g, "").replace("−", "-");
    const mult = m.endsWith("M") ? 1e6 : m.endsWith("k") ? 1e3 : 1;
    return Math.round(Number(m.replace(/[kM]$/, "")) * mult * 100) / 100;
  }
  if (t === "number" || t === "percent") return Number(v.replace(/[,%\s]/g, ""));
  return v;
}

export function tableToExport(table: HTMLTableElement) {
  const headRow = table.tHead?.rows[table.tHead.rows.length - 1] ?? null;
  const bodyRows = Array.from(table.tBodies).flatMap((b) => Array.from(b.rows));
  const rows = (headRow ? bodyRows : bodyRows.slice(1)).filter((r) => r.cells.length > 1 || bodyRows.length === 1);
  const header = headRow ?? bodyRows[0];
  const names = header ? Array.from(header.cells).map((c) => cellText(c)) : [];
  const width = Math.max(names.length, ...rows.map((r) => r.cells.length), 0);
  const raw = rows.map((r) => Array.from({ length: width }, (_, i) => (r.cells[i] ? cellText(r.cells[i]) : "")));
  // drop columns that hold nothing to read (button-only columns with no header)
  const keep = Array.from({ length: width }, (_, i) => i).filter((i) => names[i] || raw.some((r) => !EMPTY.has(r[i])));
  const types = keep.map((i) => columnType(raw.map((r) => r[i])));
  return {
    columns: keep.map((i, k) => ({ name: names[i] || `Column ${i + 1}`, type: types[k] })),
    rows: raw.map((r) => keep.map((i, k) => toValue(r[i], types[k]))),
  };
}

function tableTitle(table: HTMLElement): string {
  const card = table.closest(".card, section, .drawer, .modal");
  const h = card?.querySelector(".card-head h3, h3, h2") ?? null;
  const page = document.querySelector(".content h1")?.textContent?.trim() ?? "Table";
  const own = h?.textContent?.replace(/\s+/g, " ").trim();
  return (own && own !== page ? `${page} - ${own}` : page).slice(0, 120);
}

export default function TableExporter() {
  const [table, setTable] = useState<HTMLTableElement | null>(null);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const hideTimer = useRef<number>();
  const btn = useRef<HTMLButtonElement>(null);
  const toast = useToast();
  const loc = useLocation();

  const place = useCallback((t: HTMLTableElement | null) => {
    if (!t || !t.isConnected) {
      setPos(null);
      return;
    }
    const r = t.getBoundingClientRect();
    setPos({ top: Math.max(r.top - 30, 4), left: Math.max(r.right - 96, 4) });
  }, []);

  useEffect(() => {
    const pick = (target: EventTarget | null) => {
      const el = target as HTMLElement | null;
      if (!el || !el.closest) return;
      if (btn.current && btn.current.contains(el)) {
        window.clearTimeout(hideTimer.current);
        return;
      }
      const t = el.closest("table") as HTMLTableElement | null;
      const ok = t && t.closest(".content, .drawer, .modal") && !t.closest("[data-no-export]") && t.tBodies.length > 0;
      if (ok) {
        window.clearTimeout(hideTimer.current);
        setTable(t);
        place(t);
      } else {
        window.clearTimeout(hideTimer.current);
        hideTimer.current = window.setTimeout(() => setTable(null), 400);
      }
    };
    const over = (e: Event) => pick(e.target);
    const move = () => setTable((t) => (place(t), t));
    document.addEventListener("mouseover", over);
    document.addEventListener("focusin", over);
    window.addEventListener("scroll", move, true);
    window.addEventListener("resize", move);
    return () => {
      document.removeEventListener("mouseover", over);
      document.removeEventListener("focusin", over);
      window.removeEventListener("scroll", move, true);
      window.removeEventListener("resize", move);
    };
  }, [place]);

  useEffect(() => setTable(null), [loc.pathname]);

  if (!table || !pos) return null;
  const run = async () => {
    const data = tableToExport(table);
    if (!data.rows.length) {
      toast("info", "This table has no rows to export.");
      return;
    }
    setBusy(true);
    try {
      const name = await download("/api/export/xlsx", "table.xlsx", { title: tableTitle(table), page: loc.pathname + loc.search, ...data });
      toast("ok", `Saved ${name} (${data.rows.length} row${data.rows.length === 1 ? "" : "s"})`);
    } catch (e: any) {
      toast("error", `Export failed: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <button
      ref={btn}
      className="table-export"
      style={{ top: pos.top, left: pos.left }}
      onClick={run}
      disabled={busy}
      title="Download the rows shown in this table as an Excel file"
    >
      {busy ? "Exporting…" : "⤓ Excel"}
    </button>
  );
}
