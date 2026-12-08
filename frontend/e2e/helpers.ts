import { APIRequestContext, Page, expect } from "@playwright/test";

export const API = "http://127.0.0.1:8100";

/** Sign in as a seeded demo user (the picker stores the choice in localStorage). */
export async function signIn(page: Page, username: string) {
  await page.addInitScript((u) => localStorage.setItem("demoUser", u), username);
}

/** Fail the test on any uncaught error in the page. */
export function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  return errors;
}

export async function apiAs(request: APIRequestContext, username: string, method: "get" | "post", url: string, data?: unknown) {
  const r = await request[method](API + url, { headers: { "X-Demo-User": username }, data });
  expect(r.ok(), `${method} ${url}: ${r.status()}`).toBeTruthy();
  return r.json();
}
