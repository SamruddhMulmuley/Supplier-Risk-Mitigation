import { locale } from "./i18n";
// Thin API client. With SSO the access token goes in Authorization: Bearer; in the
// local demo the picked identity goes in X-Demo-User. The server enforces roles.
import { accessToken } from "./auth";

export const USER_KEY = "demoUser";

export function currentUser(): string | null {
  return localStorage.getItem(USER_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = accessToken();
  const u = currentUser();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  else if (u) headers["X-Demo-User"] = u;
  const r = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const text = await r.text();
  if (r.status === 401 && token) window.dispatchEvent(new Event("auth-expired"));
  if (!r.ok) {
    let msg = text;
    try {
      const j = JSON.parse(text);
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch {
      /* plain text */
    }
    throw new ApiError(r.status, msg);
  }
  try {
    return JSON.parse(text) as T;
  } catch {
    return text as unknown as T;
  }
}

export const api = {
  get: <T = any>(url: string) => req<T>("GET", url),
  post: <T = any>(url: string, body?: unknown) => req<T>("POST", url, body ?? {}),
  patch: <T = any>(url: string, body: unknown) => req<T>("PATCH", url, body),
  put: <T = any>(url: string, body: unknown) => req<T>("PUT", url, body),
  del: <T = any>(url: string) => req<T>("DELETE", url),
};

/** Query string from an object; empty, null and undefined values are left out. */
export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== "" && v !== null && v !== undefined && v !== false) p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}

export const fmt = {
  n: (v: number | null | undefined, digits = 0) =>
    v === null || v === undefined ? "—" : v.toLocaleString(locale(), { maximumFractionDigits: digits }),
  money: (v: number | null | undefined) =>
    v === null || v === undefined ? "—" : "$" + v.toLocaleString(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
  date: (iso: string | null | undefined) => {
    if (!iso) return "—";
    const d = new Date(iso.length === 10 ? iso + "T00:00:00" : iso);
    return d.toLocaleDateString(locale(), { weekday: "short", month: "short", day: "numeric" });
  },
  /** "1 part", "4 parts" */
  plural: (n: number, word: string, many?: string) => `${n.toLocaleString(locale())} ${n === 1 ? word : many ?? word + "s"}`,
  bytes: (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`),
  dt: (iso: string | null | undefined) => (iso ? new Date(iso + (iso.endsWith("Z") ? "" : "Z")).toLocaleString(locale()) : "—"),
};

/** Fetch a file with the user's identity and save it. The server names the file
 *  (Content-Disposition); `fallback` is used when it does not. */
export async function download(url: string, fallback: string, body?: unknown): Promise<string> {
  const headers: Record<string, string> = {};
  const token = accessToken();
  const u = currentUser();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  else if (u) headers["X-Demo-User"] = u;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const r = await fetch(url, { method: body === undefined ? "GET" : "POST", headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!r.ok) {
    const text = await r.text();
    let msg = text;
    try {
      const j = JSON.parse(text);
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch {
      /* plain text */
    }
    throw new ApiError(r.status, msg);
  }
  const name = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") ?? "")?.[1] ?? fallback;
  const blob = await r.blob();
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 10_000);
  return name;
}
