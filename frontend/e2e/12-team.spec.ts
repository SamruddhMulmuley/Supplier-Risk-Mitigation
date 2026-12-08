import { expect, test } from "@playwright/test";
import { API, apiAs, signIn, watchErrors } from "./helpers";

test("a mention on an incident reaches the person, who opens the discussion from the bell", async ({ browser }) => {
  const ana = await browser.newPage();
  const errors = watchErrors(ana);
  await signIn(ana, "ana.buyer");
  await ana.goto("/incidents");
  await ana.getByRole("link", { name: /Tornado damage at Precision Valve/ }).first().click();
  const talk = ana.locator("#discussion");
  await talk.getByLabel("New comment").fill("Restart slipped twice. @pat");
  await talk.getByRole("option", { name: /Pat Morgan/ }).click(); // pick from the suggestions
  await talk.getByLabel("New comment").pressSequentially("should we keep FLOW-IND on standby?");
  await expect(talk).toContainText("Pat Morgan will be notified");
  await talk.getByRole("button", { name: "Post" }).click();
  await expect(talk.locator(".mention", { hasText: "@pat.approver" })).toBeVisible();
  expect(errors).toEqual([]);

  const pat = await browser.newPage();
  await signIn(pat, "pat.approver");
  await pat.goto("/home");
  const bell = pat.getByRole("button", { name: /Notifications, [1-9]\d* unread/ });
  await bell.click();
  await pat.getByRole("dialog", { name: "Notifications" }).getByRole("button", { name: /Ana Ortiz mentioned you/ }).first().click();
  await expect(pat).toHaveURL(/\/incidents\/\d+#discussion/);
  await expect(pat.locator("#discussion")).toContainText("should we keep FLOW-IND on standby?");
  await expect(pat.getByRole("button", { name: "Notifications, 0 unread" })).toBeVisible(); // opening the thread read it
});

test("a manager approves on a phone, and a rejection needs a reason", async ({ page, request }) => {
  const errors = watchErrors(page);
  const meta = await apiAs(request, "ana.buyer", "get", "/api/meta");
  const part = meta.parts.find((p: any) => p.part_number === "BRK-200").id;
  const plant = meta.plants.find((p: any) => p.code === "PLT-A").id;
  const propose = (rationale: string) =>
    apiAs(request, "ana.buyer", "post", "/api/decisions", { part_id: part, plant_id: plant, option: "expedite", rationale, owner: "ana.buyer", due_date: meta.today });
  const a = await propose("E2E phone approval: fly 100 brackets");
  const b = await propose("E2E phone rejection: fly 300 brackets");

  await page.setViewportSize({ width: 375, height: 812 });
  await signIn(page, "pat.approver");
  await page.goto("/approvals");
  const cardA = page.getByRole("article", { name: `Decision #${a.id}` });
  await cardA.getByRole("button", { name: "Approve" }).click();
  await cardA.getByRole("button", { name: "Confirm approval" }).click();
  await expect(page.getByText(`Decision #${a.id} approved.`)).toBeVisible();
  await expect(page.getByRole("article", { name: `Decision #${a.id}` })).toHaveCount(0);

  const cardB = page.getByRole("article", { name: `Decision #${b.id}` });
  await cardB.getByRole("button", { name: "Reject" }).click();
  const confirm = cardB.getByRole("button", { name: "Confirm rejection" });
  await expect(confirm).toBeDisabled();
  await cardB.getByLabel(/Why is it rejected/).fill("Sea freight arrives in time");
  await confirm.click();
  await expect(page.getByText(`Decision #${b.id} rejected.`)).toBeVisible();
  // nothing on the page is wider than the phone
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  expect(errors).toEqual([]);
});

test("a saved view becomes the default for its page", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "raj.planner");
  await page.goto("/decisions");
  await page.getByRole("tab", { name: /^Rejected/ }).click();
  await expect(page).toHaveURL(/status=rejected/);
  await page.getByRole("button", { name: /Views/ }).click();
  await page.getByRole("button", { name: "Save current filters…" }).click();
  await page.getByLabel("View name").fill("Rejected ones");
  await page.getByLabel("Open this view when I open the page").check();
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("View “Rejected ones” saved.")).toBeVisible();

  await page.getByRole("navigation").getByRole("link", { name: "My day" }).click();
  await page.getByRole("navigation").getByRole("link", { name: "Decisions" }).click();
  await expect(page).toHaveURL(/status=rejected/); // the default opened by itself
  await expect(page.getByRole("button", { name: /Rejected ones/ })).toBeVisible();
  expect(errors).toEqual([]);
});

test("language and dark mode are personal and remembered", async ({ page, request }) => {
  const errors = watchErrors(page);
  await signIn(page, "quinn.sqe");
  await page.goto("/home");
  await page.getByRole("button", { name: "Preferences" }).click();
  await page.getByRole("dialog", { name: "Preferences" }).getByRole("combobox").selectOption("de");
  await page.getByRole("radio", { name: "Dunkel" }).click();
  await expect(page.getByRole("navigation").getByRole("link", { name: "Freigaben" })).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.locator("html")).toHaveAttribute("lang", "de");

  await page.reload();
  await expect(page.getByRole("navigation").getByRole("link", { name: "Tagesausnahmen" })).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const saved = await (await request.get(API + "/api/me/preferences", { headers: { "X-Demo-User": "quinn.sqe" } })).json();
  expect(saved).toMatchObject({ language: "de", theme: "dark" });
  // someone else on the same app keeps their own settings
  expect((await (await request.get(API + "/api/me/preferences", { headers: { "X-Demo-User": "ana.buyer" } })).json()).theme).toBe("system");
  expect(errors).toEqual([]);
});
