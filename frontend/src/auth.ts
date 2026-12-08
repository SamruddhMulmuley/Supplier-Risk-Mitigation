// SSO sign-in (AUTH_MODE=oidc): OpenID Connect Authorization Code flow with PKCE.
// Tokens live in sessionStorage (cleared when the tab closes); the API verifies them.
export type AuthConfig =
  | { mode: "demo" }
  | { mode: "oidc"; issuer: string; client_id: string; scopes: string; authorization_endpoint: string; token_endpoint: string; end_session_endpoint?: string | null };

const TOKEN = "sr.access_token";
const ID_TOKEN = "sr.id_token";
const EXPIRES = "sr.expires_at";
const PENDING = "sr.pkce";
export const CALLBACK_PATH = "/auth/callback";

export function accessToken(): string | null {
  const t = sessionStorage.getItem(TOKEN);
  const exp = Number(sessionStorage.getItem(EXPIRES) || 0);
  if (t && exp && Date.now() > exp) {
    clearTokens();
    return null;
  }
  return t;
}

export function clearTokens() {
  [TOKEN, ID_TOKEN, EXPIRES].forEach((k) => sessionStorage.removeItem(k));
}

const b64url = (bytes: ArrayBuffer | Uint8Array) =>
  btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
const random = (n = 32) => b64url(crypto.getRandomValues(new Uint8Array(n)));
const redirectUri = () => window.location.origin + CALLBACK_PATH;

export async function startLogin(cfg: Extract<AuthConfig, { mode: "oidc" }>) {
  const verifier = random(48);
  const state = random(16);
  const nonce = random(16);
  const challenge = b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
  const back = window.location.pathname + window.location.search;
  sessionStorage.setItem(PENDING, JSON.stringify({ verifier, state, nonce, back: back.startsWith(CALLBACK_PATH) ? "/" : back }));
  const q = new URLSearchParams({
    response_type: "code",
    client_id: cfg.client_id,
    redirect_uri: redirectUri(),
    scope: cfg.scopes,
    state,
    nonce,
    code_challenge: challenge,
    code_challenge_method: "S256",
  });
  window.location.assign(`${cfg.authorization_endpoint}?${q}`);
}

/** Exchanges the ?code= for tokens. Returns the path the user started from. */
export async function finishLogin(cfg: Extract<AuthConfig, { mode: "oidc" }>): Promise<string> {
  const params = new URLSearchParams(window.location.search);
  const pending = JSON.parse(sessionStorage.getItem(PENDING) || "null");
  sessionStorage.removeItem(PENDING);
  if (params.get("error")) throw new Error(params.get("error_description") || params.get("error") || "Sign-in failed");
  if (!pending || params.get("state") !== pending.state) throw new Error("Sign-in response did not match this browser tab. Please try again.");
  const r = await fetch(cfg.token_endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code: params.get("code") || "",
      redirect_uri: redirectUri(),
      client_id: cfg.client_id,
      code_verifier: pending.verifier,
    }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok || !j.access_token) throw new Error(j.error_description || j.error || `Token exchange failed (${r.status})`);
  sessionStorage.setItem(TOKEN, j.access_token);
  if (j.id_token) sessionStorage.setItem(ID_TOKEN, j.id_token);
  sessionStorage.setItem(EXPIRES, String(Date.now() + (Number(j.expires_in) || 3600) * 1000 - 30_000));
  return pending.back || "/";
}

export function logout(cfg: AuthConfig) {
  const idt = sessionStorage.getItem(ID_TOKEN);
  clearTokens();
  if (cfg.mode === "oidc" && cfg.end_session_endpoint) {
    const q = new URLSearchParams({ post_logout_redirect_uri: window.location.origin + "/", client_id: cfg.client_id });
    if (idt) q.set("id_token_hint", idt);
    window.location.assign(`${cfg.end_session_endpoint}?${q}`);
  } else {
    window.location.assign("/");
  }
}
