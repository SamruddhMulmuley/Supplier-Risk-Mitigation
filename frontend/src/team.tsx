/** Team and usability (Batch 13): discussions with @mentions, the notifications bell,
 *  saved views on list pages, and the preferences menu (language, theme). */
import { Fragment, ReactNode, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { api, fmt } from "./api";
import { useLoad } from "./components";
import { LANGS, t } from "./i18n";
import { Modal, useToast } from "./ui";

type Person = { username: string; name: string };

/* ------------------------------------------------------------------ comment text */

/** Comment text with @mentions of real people highlighted. Plain text only: React escapes it. */
function Body({ text, mentions }: { text: string; mentions: string[] }) {
  if (!mentions.length) return <>{text}</>;
  const known = new Set(mentions.map((m) => m.toLowerCase()));
  const parts = text.split(/(@[A-Za-z0-9][A-Za-z0-9._-]{1,63})/g);
  return (
    <>
      {parts.map((p, i) =>
        p.startsWith("@") && known.has(p.slice(1).replace(/[.]+$/, "").toLowerCase()) ? (
          <span key={i} className="mention">
            {p}
          </span>
        ) : (
          <Fragment key={i}>{p}</Fragment>
        ),
      )}
    </>
  );
}

/** A textarea that suggests people after "@". */
function MentionBox({
  value,
  onChange,
  people,
  placeholder,
  label,
  autoFocus,
  onSubmit,
}: {
  value: string;
  onChange: (v: string) => void;
  people: Person[];
  placeholder: string;
  label: string;
  autoFocus?: boolean;
  onSubmit?: () => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const [caret, setCaret] = useState(0);
  const [pick, setPick] = useState(0);
  const m = /(^|[\s(])@([A-Za-z0-9._-]*)$/.exec(value.slice(0, caret));
  const query = m ? m[2].toLowerCase() : null;
  const options =
    query === null ? [] : people.filter((p) => p.username.toLowerCase().includes(query) || p.name.toLowerCase().includes(query)).slice(0, 6);
  useEffect(() => setPick(0), [query]);
  const pendingCaret = useRef<number | null>(null);
  // put the cursor after the inserted name as soon as the new text is on screen, before any more typing
  useLayoutEffect(() => {
    if (pendingCaret.current === null || !ref.current) return;
    ref.current.focus();
    ref.current.setSelectionRange(pendingCaret.current, pendingCaret.current);
    setCaret(pendingCaret.current);
    pendingCaret.current = null;
  }, [value]);
  const choose = (p: Person) => {
    const before = value.slice(0, caret).replace(/@([A-Za-z0-9._-]*)$/, `@${p.username} `);
    pendingCaret.current = before.length;
    onChange(before + value.slice(caret));
  };
  return (
    <div className="mention-box">
      <textarea
        ref={ref}
        value={value}
        autoFocus={autoFocus}
        placeholder={placeholder}
        aria-label={label}
        onChange={(e) => {
          onChange(e.target.value);
          setCaret(e.target.selectionStart);
        }}
        onSelect={(e) => setCaret((e.target as HTMLTextAreaElement).selectionStart)}
        onKeyDown={(e) => {
          if (options.length) {
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              setPick((i) => (i + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
              return;
            }
            if (e.key === "Enter" || e.key === "Tab") {
              e.preventDefault();
              choose(options[pick]);
              return;
            }
          }
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && onSubmit) {
            e.preventDefault();
            onSubmit();
          }
        }}
      />
      {options.length > 0 && (
        <ul className="mention-list" role="listbox" aria-label="People">
          {options.map((p, i) => (
            <li key={p.username} role="option" aria-selected={i === pick} className={i === pick ? "on" : ""} onMouseDown={(e) => (e.preventDefault(), choose(p))}>
              <strong>{p.name}</strong> <span className="muted">@{p.username}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ discussion */

export function Comments({ entity, id, onCount }: { entity: "incident" | "decision"; id: number; onCount?: (n: number) => void }) {
  const toast = useToast();
  const { data, reload, error } = useLoad<any>(`/api/comments?entity_type=${entity}&entity_id=${id}`, [entity, id]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [editText, setEditText] = useState("");
  const people: Person[] = data?.people ?? [];
  const list: any[] = data?.comments ?? [];
  const live = list.filter((c) => !c.deleted).length;
  useEffect(() => {
    if (data) {
      onCount?.(live);
      if (window.location.hash === "#discussion") document.getElementById("discussion")?.scrollIntoView({ block: "start" });
      window.dispatchEvent(new Event("notifications-changed")); // opening the thread marks it read
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);
  const known = useMemo(() => new Map(people.map((p) => [p.username.toLowerCase(), p.name])), [people]);
  const willNotify = Array.from(new Set(Array.from(text.matchAll(/@([A-Za-z0-9._-]+)/g)).map((m) => m[1].replace(/[.]+$/, "").toLowerCase())))
    .filter((u) => known.has(u))
    .map((u) => known.get(u)!);

  const post = async () => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      await api.post("/api/comments", { entity_type: entity, entity_id: id, body: text });
      setText("");
      reload();
    } catch (e: any) {
      toast("error", e.message);
    } finally {
      setBusy(false);
    }
  };
  const save = async (cid: number) => {
    try {
      await api.patch(`/api/comments/${cid}`, { body: editText });
      setEditing(null);
      reload();
    } catch (e: any) {
      toast("error", e.message);
    }
  };
  const remove = async (cid: number) => {
    if (!window.confirm(t("c.confirmDelete"))) return;
    try {
      await api.del(`/api/comments/${cid}`);
      reload();
    } catch (e: any) {
      toast("error", e.message);
    }
  };

  return (
    <div className="comments">
      {error && <div className="error-box">{error}</div>}
      {data && !list.length && <p className="muted small">{t("c.none")}</p>}
      <ol className="comment-list">
        {list.map((c) => (
          <li key={c.id} className={c.deleted ? "deleted" : ""}>
            <div className="comment-head">
              <span className="avatar" aria-hidden>
                {c.author_name
                  .split(" ")
                  .map((w: string) => w[0])
                  .join("")
                  .slice(0, 2)}
              </span>
              <strong>{c.author_name}</strong>
              <span className="muted small">
                {fmt.dt(c.created_at)}
                {c.edited_at && ` · ${t("c.edited")}`}
              </span>
              {editing !== c.id && (c.can_edit || c.can_delete) && (
                <span className="comment-tools">
                  {c.can_edit && (
                    <button
                      className="link-btn"
                      onClick={() => {
                        setEditing(c.id);
                        setEditText(c.body);
                      }}
                    >
                      {t("c.edit")}
                    </button>
                  )}
                  {c.can_delete && (
                    <button className="link-btn" onClick={() => remove(c.id)}>
                      {t("c.delete")}
                    </button>
                  )}
                </span>
              )}
            </div>
            {c.deleted ? (
              <p className="muted small comment-body">{t("c.removed", { who: c.deleted_by })}</p>
            ) : editing === c.id ? (
              <div className="comment-edit">
                <MentionBox value={editText} onChange={setEditText} people={people} placeholder={t("c.placeholder")} label="Edit comment" autoFocus onSubmit={() => save(c.id)} />
                <div className="row-actions">
                  <button onClick={() => setEditing(null)}>{t("c.cancel")}</button>
                  <button className="primary" disabled={!editText.trim()} onClick={() => save(c.id)}>
                    {t("c.save")}
                  </button>
                </div>
              </div>
            ) : (
              <p className="comment-body">
                <Body text={c.body} mentions={c.mentions} />
              </p>
            )}
          </li>
        ))}
      </ol>
      {data &&
        (data.can_comment ? (
          <div className="comment-new">
            <MentionBox value={text} onChange={setText} people={people} placeholder={t("c.placeholder")} label="New comment" onSubmit={post} />
            <div className="row-actions">
              <span className="muted small">{willNotify.length > 0 && t("c.mentionHint", { n: willNotify.join(", ") })}</span>
              <button className="primary" disabled={busy || !text.trim()} onClick={post}>
                {busy ? t("c.posting") : t("c.post")}
              </button>
            </div>
          </div>
        ) : (
          <p className="muted small">{t("c.readonly")}</p>
        ))}
    </div>
  );
}

/* ------------------------------------------------------------------ notifications */

export function NotificationBell() {
  const loc = useLocation();
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<any>(null);
  const box = useRef<HTMLDivElement>(null);
  const load = () =>
    api
      .get("/api/notifications")
      .then(setData)
      .catch(() => {});
  useEffect(() => {
    load();
    const iv = window.setInterval(load, 60000);
    const h = () => load();
    window.addEventListener("notifications-changed", h);
    return () => {
      window.clearInterval(iv);
      window.removeEventListener("notifications-changed", h);
    };
  }, []);
  useEffect(() => {
    load();
    setOpen(false);
  }, [loc.pathname]);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const k = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", k);
    return () => {
      document.removeEventListener("mousedown", h);
      document.removeEventListener("keydown", k);
    };
  }, [open]);
  const unread = data?.unread ?? 0;
  const go = async (n: any) => {
    if (!n.read) await api.post("/api/notifications/read", { ids: [n.id] }).catch(() => {});
    setOpen(false);
    nav(n.link);
    load();
  };
  return (
    <div className="bell" ref={box}>
      <button className="icon-btn bell-btn" aria-label={t("notif.button", { n: unread })} aria-expanded={open} onClick={() => setOpen(!open)}>
        <span aria-hidden>🔔</span>
        {unread > 0 && <span className="bell-count">{unread > 99 ? "99+" : unread}</span>}
      </button>
      {open && (
        <div className="popover notif-pop" role="dialog" aria-label={t("notif.title")}>
          <header>
            <strong>{t("notif.title")}</strong>
            {unread > 0 && (
              <button
                className="link-btn"
                onClick={async () => {
                  await api.post("/api/notifications/read", { all: true });
                  load();
                }}
              >
                {t("notif.allread")}
              </button>
            )}
          </header>
          {data && !data.items.length && <p className="muted small" style={{ padding: "8px 12px" }}>{t("notif.none")}</p>}
          <ul>
            {(data?.items ?? []).map((n: any) => (
              <li key={n.id} className={n.read ? "" : "unread"}>
                <button onClick={() => go(n)}>
                  <span className="notif-line">
                    <strong>{t(n.kind === "mention" ? "notif.mention" : "notif.reply", { who: n.actor_name })}</strong>
                    <span className="muted small">{fmt.dt(n.created_at)}</span>
                  </span>
                  <span className="small">{n.entity_label}</span>
                  <span className="small muted notif-excerpt">{n.excerpt || t("notif.removed")}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ preferences */

export type Prefs = { language: string | null; theme: string };

export function PrefsMenu({ prefs, onChange }: { prefs: Prefs; onChange: (p: Partial<Prefs> & { follow_browser?: boolean }) => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false);
    const k = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", k);
    return () => {
      document.removeEventListener("mousedown", h);
      document.removeEventListener("keydown", k);
    };
  }, [open]);
  return (
    <div className="bell" ref={box}>
      <button className="icon-btn" aria-label={t("prefs.title")} aria-expanded={open} onClick={() => setOpen(!open)}>
        <span aria-hidden>⚙</span>
      </button>
      {open && (
        <div className="popover prefs-pop" role="dialog" aria-label={t("prefs.title")}>
          <header>
            <strong>{t("prefs.title")}</strong>
          </header>
          <div className="prefs-body">
            <label className="field">
              <span>{t("prefs.language")}</span>
              <select
                aria-label={t("prefs.language")}
                value={prefs.language ?? ""}
                onChange={(e) => (e.target.value ? onChange({ language: e.target.value }) : onChange({ follow_browser: true }))}
              >
                <option value="">{t("prefs.browser")}</option>
                {LANGS.map((l) => (
                  <option key={l.value} value={l.value}>
                    {l.label}
                  </option>
                ))}
              </select>
            </label>
            <div className="field">
              <span>{t("prefs.theme")}</span>
              <div className="seg" role="radiogroup" aria-label={t("prefs.theme")}>
                {(["system", "light", "dark"] as const).map((th) => (
                  <button key={th} role="radio" aria-checked={prefs.theme === th} className={prefs.theme === th ? "on" : ""} onClick={() => onChange({ theme: th })}>
                    {t(`prefs.${th}`)}
                  </button>
                ))}
              </div>
            </div>
            <p className="muted small" style={{ margin: 0 }}>
              {t("prefs.note")}
            </p>
          </div>
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ saved views */

const DROP = new Set(["item", "offset", "tab"]);

/** The page's filters as a stable string: what a saved view stores. */
export function filterString(search: string): string {
  const p = new URLSearchParams(search);
  const pairs = Array.from(p.entries())
    .filter(([k, v]) => !DROP.has(k) && v !== "")
    .sort(([a, x], [b, y]) => (a === b ? x.localeCompare(y) : a.localeCompare(b)));
  return new URLSearchParams(pairs).toString();
}

export function SavedViews({ page }: { page: "exceptions" | "incidents" | "decisions" | "audit" }) {
  const loc = useLocation();
  const nav = useNavigate();
  const toast = useToast();
  const { data, reload } = useLoad<any[]>(`/api/views?page=${page}`, [page]);
  const [saving, setSaving] = useState(false);
  const [open, setOpen] = useState(false);
  const applied = useRef(false);
  const current = filterString(loc.search);
  const views = data ?? [];
  const active = views.find((v) => v.params === current && current !== "");

  // a default view opens when the page is opened without filters (once per visit to the page)
  useEffect(() => {
    if (applied.current || !data) return;
    applied.current = true;
    const d = data.find((v) => v.is_default);
    if (d && !current && d.params) {
      nav({ search: `?${d.params}` }, { replace: true });
      toast("info", t("v.opened", { name: d.name }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  const keep = new URLSearchParams(loc.search);
  const openView = (params: string) => {
    const n = new URLSearchParams(params);
    for (const k of DROP) if (k !== "offset" && keep.get(k)) n.set(k, keep.get(k)!);
    nav({ search: n.toString() ? `?${n}` : "" });
    setOpen(false);
  };
  const toggleDefault = async (v: any) => {
    await api.patch(`/api/views/${v.id}`, { is_default: !v.is_default });
    reload();
  };
  const remove = async (v: any) => {
    await api.del(`/api/views/${v.id}`);
    reload();
  };
  return (
    <div className="views">
      <div className="bell">
        <button className={`views-btn ${active ? "on" : ""}`} aria-expanded={open} onClick={() => setOpen(!open)}>
          ☰ {active ? active.name : t("v.views")}
          {views.length > 0 && !active && <span className="chip-count">{views.length}</span>}
        </button>
        {open && (
          <ViewsPopover onClose={() => setOpen(false)}>
            <ul className="views-list">
              <li>
                <button className="views-item" onClick={() => openView("")}>
                  {t("v.all")}
                </button>
              </li>
              {views.map((v) => (
                <li key={v.id} className={v.params === current ? "on" : ""}>
                  <button className="views-item" onClick={() => openView(v.params)}>
                    {v.name} {v.is_default && <span className="badge blue">{t("v.isDefault")}</span>}
                  </button>
                  <span className="views-tools">
                    <button className="link-btn" title={v.is_default ? t("v.unDefault") : t("v.makeDefault")} aria-label={`${v.is_default ? t("v.unDefault") : t("v.makeDefault")}: ${v.name}`} onClick={() => toggleDefault(v)}>
                      {v.is_default ? "★" : "☆"}
                    </button>
                    <button className="link-btn" title={t("v.delete")} aria-label={`${t("v.delete")}: ${v.name}`} onClick={() => remove(v)}>
                      ×
                    </button>
                  </span>
                </li>
              ))}
            </ul>
            <footer>
              <button
                onClick={() => {
                  if (!current) {
                    toast("info", t("v.none"));
                    return;
                  }
                  setOpen(false);
                  setSaving(true);
                }}
              >
                {t("v.save")}
              </button>
            </footer>
          </ViewsPopover>
        )}
      </div>
      {saving && (
        <SaveViewModal
          page={page}
          params={current}
          onClose={() => setSaving(false)}
          onSaved={(name) => {
            setSaving(false);
            reload();
            toast("ok", t("v.saved", { name }));
          }}
        />
      )}
    </div>
  );
}

function ViewsPopover({ children, onClose }: { children: ReactNode; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => box.current && !box.current.parentElement?.contains(e.target as Node) && onClose();
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", k);
    return () => {
      document.removeEventListener("mousedown", h);
      document.removeEventListener("keydown", k);
    };
  }, [onClose]);
  return (
    <div className="popover views-pop" ref={box}>
      {children}
    </div>
  );
}

function SaveViewModal({ page, params, onClose, onSaved }: { page: string; params: string; onClose: () => void; onSaved: (name: string) => void }) {
  const [name, setName] = useState("");
  const [def, setDef] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const save = async () => {
    setErr(null);
    try {
      await api.post("/api/views", { page, name: name.trim(), params, is_default: def });
      onSaved(name.trim());
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <Modal
      title={t("v.saveTitle")}
      onClose={onClose}
      width={420}
      footer={
        <>
          <button onClick={onClose}>{t("c.cancel")}</button>
          <button className="primary" disabled={!name.trim()} onClick={save}>
            {t("c.save")}
          </button>
        </>
      }
    >
      <label className="field">
        <span>{t("v.name")}</span>
        <input autoFocus value={name} maxLength={60} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && name.trim() && save()} aria-label="View name" />
      </label>
      <p className="muted small">
        {Array.from(new URLSearchParams(params).entries())
          .map(([k, v]) => `${k}: ${v}`)
          .join(" · ")}
      </p>
      <label className="check">
        <input type="checkbox" checked={def} onChange={(e) => setDef(e.target.checked)} /> {t("v.default")}
      </label>
      {err && <div className="error-box">{err}</div>}
    </Modal>
  );
}

/** "3 comments" in the current language. */
export const commentCount = (n: number) => (n === 1 ? t("c.count1") : t("c.count", { n }));

export function DiscussLink({ to, n }: { to: string; n: number }) {
  return (
    <Link to={to} className="small discuss-link">
      💬 {commentCount(n)}
    </Link>
  );
}

/** A filter kept in the URL, so it can be bookmarked, shared and saved as a view. */
export function useParam(key: string, def = ""): [string, (v: string) => void] {
  const [sp, setSp] = useSearchParams();
  const value = sp.get(key) ?? def;
  const set = (v: string) => {
    const n = new URLSearchParams(window.location.search);
    if (v && v !== def) n.set(key, v);
    else n.delete(key);
    setSp(n, { replace: true });
  };
  return [value, set];
}
