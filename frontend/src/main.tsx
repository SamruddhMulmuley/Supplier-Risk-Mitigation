import React, { useCallback, useEffect, useState } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { USER_KEY, api, fmt } from "./api";
import { User, UserCtx } from "./ctx";
import { ToastProvider } from "./ui";
import { AuthConfig, CALLBACK_PATH, accessToken, clearTokens, finishLogin, logout, startLogin } from "./auth";
import SearchPalette from "./Search";
import "./styles.css";
import Home from "./pages/Home";
import Exceptions from "./pages/Exceptions";
import Incidents, { IncidentDetail } from "./pages/Incidents";
import Suppliers, { SupplierProfile } from "./pages/Suppliers";
import Parts, { PartDetail } from "./pages/Parts";
import Assessments from "./pages/Assessments";
import Actions from "./pages/Actions";
import Imports from "./pages/Imports";
import IntegrationsPage from "./pages/Integrations";
import Decisions from "./pages/Decisions";
import Audit from "./pages/Audit";
import Readiness from "./pages/Readiness";
import ChainMapPage, { SinglePointsPage } from "./pages/Chain";
import ContainmentsPage, { CarDetail, CarsPage, ContainmentDetail } from "./pages/Quality";
import SignalsPage from "./pages/Signals";
import PlanningPage, { ReplayPage } from "./pages/Planning";
import SupplierWorkPage from "./pages/SupplierWork";
import PortalApp from "./pages/Portal";
import LeadershipPage from "./pages/Leadership";
import TableExporter from "./TableExport";
import ApprovalsPage from "./pages/Approvals";
import AssistantPage from "./pages/Assistant";
import { NotificationBell, Prefs, PrefsMenu } from "./team";
import { Lang, browserLang, setLang, t } from "./i18n";

const roleHelp = (role: string) => (role === "viewer" ? t("shell.viewer") : "");

const PREFS_KEY = (u: string | null) => `prefs:${u ?? ""}`;
function cachedPrefs(u: string | null): Prefs {
  try {
    return JSON.parse(localStorage.getItem(PREFS_KEY(u)) ?? "") as Prefs;
  } catch {
    return { language: null, theme: "system" };
  }
}

/** Light or dark on <html>, following the device when the choice is "system". */
function useTheme(theme: string) {
  const [dark, setDark] = useState(() => window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!mq) return;
    const h = () => setDark(mq.matches);
    mq.addEventListener("change", h);
    return () => mq.removeEventListener("change", h);
  }, []);
  const resolved = theme === "dark" || (theme === "system" && dark) ? "dark" : "light";
  useEffect(() => {
    document.documentElement.dataset.theme = resolved;
  }, [resolved]);
}

function App() {
  const [auth, setAuth] = useState<AuthConfig | null>(null);
  const [authErr, setAuthErr] = useState<string | null>(null);
  const [tokenVersion, setTokenVersion] = useState(0);
  const [users, setUsers] = useState<User[]>([]);
  const [username, setUsername] = useState<string | null>(localStorage.getItem(USER_KEY));
  const [me, setMe] = useState<User | null>(null);
  const [meta, setMeta] = useState<any>(null);
  const [summary, setSummary] = useState<any>(null);
  const [searchOpen, setSearchOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [prefs, setPrefs] = useState<Prefs>(() => cachedPrefs(localStorage.getItem(USER_KEY)));
  const loc = useLocation();
  const nav = useNavigate();
  const oidc = auth?.mode === "oidc" ? auth : null;
  const atCallback = loc.pathname === CALLBACK_PATH;

  useEffect(() => {
    api.get<AuthConfig>("/api/auth/config").then(setAuth).catch((e) => setAuthErr(e.message));
  }, []);
  useEffect(() => {
    if (!oidc || !atCallback) return;
    finishLogin(oidc)
      .then((back) => {
        setAuthErr(null);
        setTokenVersion((v) => v + 1);
        nav(back, { replace: true });
      })
      .catch((e) => {
        setAuthErr(e.message);
        nav("/", { replace: true });
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [oidc]);
  useEffect(() => {
    if (!auth || atCallback) return;
    if (auth.mode === "demo") {
      api.get<User[]>("/api/users").then(setUsers);
    } else if (accessToken()) {
      api.get<User>("/api/me").then(setMe).catch((e) => setAuthErr(e.message));
      api.get<User[]>("/api/users").then(setUsers).catch(() => {});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auth, tokenVersion]);
  useEffect(() => {
    const h = () => {
      clearTokens();
      setMe(null);
      setAuthErr("Your session has ended. Please sign in again.");
    };
    window.addEventListener("auth-expired", h);
    return () => window.removeEventListener("auth-expired", h);
  }, []);

  const user = oidc ? me : users.find((u) => u.username === username) ?? null;
  const ident = user?.username ?? null;
  // language and theme: the person's saved choice, cached so the page doesn't flash before it loads
  setLang((prefs.language as Lang | null) ?? browserLang());
  useTheme(prefs.theme);
  useEffect(() => {
    if (!ident) return;
    setPrefs(cachedPrefs(ident));
    api
      .get<Prefs>("/api/me/preferences")
      .then((p) => {
        setPrefs(p);
        localStorage.setItem(PREFS_KEY(ident), JSON.stringify({ language: p.language, theme: p.theme }));
      })
      .catch(() => {});
  }, [ident]);
  const changePrefs = (p: Partial<Prefs> & { follow_browser?: boolean }) => {
    const next = { ...prefs, ...(p.follow_browser ? { language: null } : {}), ...(p.language !== undefined ? { language: p.language } : {}), ...(p.theme ? { theme: p.theme } : {}) };
    setPrefs(next);
    localStorage.setItem(PREFS_KEY(ident), JSON.stringify(next));
    api.put<Prefs>("/api/me/preferences", p).catch(() => {});
  };
  const refresh = useCallback(() => {
    if (ident) api.get("/api/summary").then(setSummary).catch(() => setSummary(null));
  }, [ident]);
  useEffect(() => {
    if (ident) api.get("/api/meta").then(setMeta).catch(() => setMeta(null));
    refresh();
  }, [ident, refresh]);
  useEffect(() => setMenuOpen(false), [loc.pathname]);
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearchOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);

  const pick = (u: string) => {
    localStorage.setItem(USER_KEY, u);
    setUsername(u);
    setSummary(null);
  };

  if (!auth) {
    return (
      <div className="login">
        <h1>Supplier Risk &amp; Resilience</h1>
        {authErr ? <p className="error-box">Cannot reach the server: {authErr}</p> : <p className="muted">Loading…</p>}
      </div>
    );
  }

  if (oidc && !user) {
    const busy = atCallback || (!!accessToken() && !authErr);
    return (
      <div className="login">
        <h1>Supplier Risk &amp; Resilience</h1>
        <p className="muted">Know which plants run short, when, and what it takes to cover the gap.</p>
        {busy ? (
          <p className="muted">Signing you in…</p>
        ) : (
          <>
            {authErr && <p className="error-box">{authErr}</p>}
            <button className="primary sso-btn" onClick={() => startLogin(oidc)}>
              Sign in with your company account
            </button>
            <p className="muted small">You'll be sent to {new URL(oidc.issuer).host} to sign in. Your access level comes from your groups there.</p>
          </>
        )}
      </div>
    );
  }

  if (!user) {
    return (
      <div className="login">
        <h1>Supplier Risk &amp; Resilience</h1>
        <p className="muted">Know which plants run short, when, and what it takes to cover the gap.</p>
        <p className="demo-banner">DEMO IDENTITY — local pilot only. Pick a seeded user; no password. Roles are enforced by the API.</p>
        <div className="user-grid">
          {users.map((u) => (
            <button key={u.username} onClick={() => pick(u.username)}>
              <strong>{u.display_name}</strong>
              <span>{u.title}</span>
              <em>{u.role}</em>
            </button>
          ))}
        </div>
      </div>
    );
  }

  const c = summary?.counts;
  type NavItem = [string, string, number | undefined, string?];
  // grouped the way the work flows: watch, respond, manage suppliers and quality, plan, then data
  const navGroups: [string | null, NavItem[]][] = [
    [null, [
      ["/home", "My day", undefined],
      ["/assistant", "Assistant", undefined],
      ["/approvals", "Approvals", c?.decisions_awaiting_me, "red"],
    ]],
    ["monitor", [
      ["/exceptions", "Daily Exceptions", c?.high, "red"],
      ["/leadership", "Leadership", undefined],
      ["/signals", "Outside Signals", c?.alerts_new, "amber"],
      ["/map", "Supply Chain Map", undefined],
    ]],
    ["respond", [
      ["/incidents", "Incidents", c?.open_incidents, "blue"],
      ["/decisions", "Decisions", undefined],
      ["/readiness", "Backup Readiness", c?.backup_gaps, "red"],
    ]],
    ["suppliers", [
      ["/suppliers", "Suppliers", undefined],
      ["/supplier-responses", "Supplier Responses", (c?.supplier_responses_new ?? 0) + (c?.surveys_to_review ?? 0), "amber"],
      ["/assessments", "Assessments", undefined],
      ["/actions", "Supplier Actions", c?.my_overdue_actions, "red"],
    ]],
    ["quality", [
      ["/containments", "Containment", c?.containments_open, "red"],
      ["/corrective-actions", "Corrective Actions", c?.cars_overdue, "red"],
    ]],
    ["plan", [
      ["/parts", "Parts & Sources", undefined],
      ["/single-points", "Single Points", undefined],
      ["/planning", "Planning Ahead", undefined],
    ]],
    ["admin", [
      ["/imports", "Imports", undefined],
      ["/integrations", "Integrations", undefined],
      ["/audit", "Audit Log", undefined],
    ]],
  ];
  return (
    <UserCtx.Provider value={{ user, meta, summary, refresh }}>
      <div className="shell">
        <aside className={menuOpen ? "open" : ""}>
          <div className="brand">
            Supplier Risk
            <small>{t("shell.workspace")}</small>
          </div>
          <button className="search-btn" onClick={() => setSearchOpen(true)}>
            <span>{t("shell.search")}</span>
            <kbd>⌘K</kbd>
          </button>
          <nav>
            {navGroups.map(([group, items]) => (
              <div key={group ?? "top"} className="nav-group" role="group" aria-label={group ? t(`navg.${group}`) : undefined}>
                {group && <div className="nav-group-title">{t(`navg.${group}`)}</div>}
                {items.map(([to, , count, tone]) => (
                  <NavLink key={to} to={to}>
                    <span>{t(`nav.${to}`)}</span>
                    {!!count && <span className={`nav-badge ${tone === "blue" ? "blue" : ""}`}>{count}</span>}
                  </NavLink>
                ))}
              </div>
            ))}
          </nav>
          <div className="aside-foot">
            {t("shell.today")}: {meta ? fmt.date(meta.today) : "…"}
            <br />
            {t("shell.refreshed")} {summary ? fmt.dt(summary.freshness.po_lines) : "…"}
          </div>
        </aside>
        <main>
          <div className="topbar">
            <button className="menu-btn" onClick={() => setMenuOpen(!menuOpen)} aria-label="Menu">
              ☰
            </button>
            <span className="topbar-spacer" />
            <NotificationBell key={ident} />
            <PrefsMenu prefs={prefs} onChange={changePrefs} />
            {oidc ? (
              <div className="who">
                <span>
                  <strong>{user.display_name}</strong> <span className="muted">· {user.role}</span>
                </span>
                <button onClick={() => logout(auth)}>{t("shell.signout")}</button>
              </div>
            ) : (
              <div>
                <span className="demo-tag">{t("shell.demo")}</span>{" "}
                <select value={user.username} onChange={(e) => pick(e.target.value)} aria-label="Demo user">
                  {users.map((u) => (
                    <option key={u.username} value={u.username}>
                      {u.display_name} — {u.role}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>
          {roleHelp(user.role) && <div className="role-banner">{roleHelp(user.role)}</div>}
          <div className="content">
            {meta && (
              <Routes>
                <Route path="/" element={<Navigate to="/home" />} />
                <Route path="/home" element={<Home />} />
                <Route path="/approvals" element={<ApprovalsPage />} />
                <Route path="/assistant" element={<AssistantPage />} />
                <Route path="/leadership" element={<LeadershipPage />} />
                <Route path="/exceptions" element={<Exceptions />} />
                <Route path="/incidents" element={<Incidents />} />
                <Route path="/incidents/:id" element={<IncidentDetail />} />
                <Route path="/incidents/:id/replay" element={<ReplayPage />} />
                <Route path="/decisions" element={<Decisions />} />
                <Route path="/suppliers" element={<Suppliers />} />
                <Route path="/suppliers/:id" element={<SupplierProfile />} />
                <Route path="/supplier-responses" element={<SupplierWorkPage />} />
                <Route path="/parts" element={<Parts />} />
                <Route path="/parts/:id" element={<PartDetail />} />
                <Route path="/readiness" element={<Readiness />} />
                <Route path="/map" element={<ChainMapPage />} />
                <Route path="/single-points" element={<SinglePointsPage />} />
                <Route path="/assessments" element={<Assessments />} />
                <Route path="/signals" element={<SignalsPage />} />
                <Route path="/planning" element={<PlanningPage />} />
                <Route path="/containments" element={<ContainmentsPage />} />
                <Route path="/containments/:id" element={<ContainmentDetail />} />
                <Route path="/corrective-actions" element={<CarsPage />} />
                <Route path="/corrective-actions/:id" element={<CarDetail />} />
                <Route path="/actions" element={<Actions />} />
                <Route path="/imports" element={<Imports />} />
                <Route path="/integrations" element={<IntegrationsPage />} />
                <Route path="/audit" element={<Audit />} />
              </Routes>
            )}
          </div>
          <TableExporter />
        </main>
      </div>
      {searchOpen && meta && (
        <SearchPalette
          meta={meta}
          onClose={() => setSearchOpen(false)}
          onGo={(to) => {
            setSearchOpen(false);
            nav(to);
          }}
        />
      )}
    </UserCtx.Provider>
  );
}

// The supplier portal is a separate app on the same origin: it never shows the internal shell
// and never sends the internal identity, only the supplier's link token.
const portal = window.location.pathname === "/portal" || window.location.pathname.startsWith("/portal/");

ReactDOM.createRoot(document.getElementById("root")!).render(
  portal ? (
    <React.StrictMode>
      <PortalApp />
    </React.StrictMode>
  ) : (
  <React.StrictMode>
    <BrowserRouter>
      <ToastProvider>
        <App />
      </ToastProvider>
    </BrowserRouter>
  </React.StrictMode>
  ),
);
