import { expect, test } from "@playwright/test";
import { apiAs, signIn, watchErrors } from "./helpers";

test("ask which plants run short next week, see why, and open a part", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "val.viewer"); // read-only users can ask too
  await page.goto("/assistant");
  await page.getByRole("button", { name: "Which plants run short next week and why?" }).click();
  const a = page.getByRole("article", { name: "Answer: Which plants run short next week and why?" });
  await expect(a).toContainText("Next week (Mon 07 Dec - Sun 13 Dec)");
  await expect(a).toContainText(/part\/plant combination\(s\) run short next week/);
  await expect(a.getByRole("row", { name: /HSE-500.*PO-7710\/1 commitment moved/ })).toBeVisible();
  await a.getByRole("row", { name: /HSE-500/ }).click();
  await expect(page).toHaveURL(/\/parts\/\d+\?plant=\d+/);
  expect(errors).toEqual([]);
});

test("a question typed in search is answered once on the Assistant page", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "ana.buyer");
  await page.goto("/home");
  await page.getByRole("button", { name: /Search/ }).first().click();
  await page.getByRole("textbox", { name: "Search" }).fill("How is Sensorix doing?");
  await expect(page.getByRole("dialog", { name: "Search" }).locator("li").first()).toContainText('Ask: "How is Sensorix doing?"');
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/assistant$/);
  await expect(page.getByRole("article", { name: /Answer: How is Sensorix doing/ })).toHaveCount(1);
  await expect(page.getByRole("article").first()).toContainText("on time 92.3% over 90 days");
  expect(errors).toEqual([]);
});

test("an outage gets a summary for leadership and a suggested response that can be saved", async ({ page, request }) => {
  const errors = watchErrors(page);
  const meta = await apiAs(request, "ana.buyer", "get", "/api/meta");
  const site = meta.sites.find((s: any) => s.code === "ACME-MTY").id;
  const inc = await apiAs(request, "ana.buyer", "post", "/api/incidents", {
    site_id: site, title: "E2E press fire at Acme", start_date: meta.today, restart_to_ship_days: 2,
    expected_restart_date: "2026-12-15",
  });
  await signIn(page, "ana.buyer");
  await page.goto(`/incidents/${inc.id}`);
  const brief = page.getByLabel("Incident summary");
  await expect(brief).toContainText(/E2E press fire at Acme: \d part\(s\) run short from/);
  await expect(brief).toContainText("BRK-200 @ PLT-A has no other approved source");
  await page.getByRole("button", { name: "Copy text" }).click();
  await expect(page.getByText("Summary copied")).toBeVisible();

  const sug = page.getByLabel("Suggested response");
  await expect(sug).toContainText("Left out of the plan: transfer from PLT-B");
  const best = sug.locator("tr.ai-best");
  await expect(best).toContainText("Combined plan: NORTH-AKR, release lot L-2611-07");
  await best.getByRole("button", { name: "Save as scenario" }).click();
  await expect(page.getByText(/Viewing saved scenario #\d+/)).toBeVisible();
  expect(errors).toEqual([]);
});

test("likely late POs show the chance, the reasons and how good the guess has been", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "raj.planner");
  await page.goto("/assistant?tab=late");
  const table = page.getByRole("table", { name: "Likely late PO lines" });
  await expect(table.getByRole("row", { name: /PO-4470\/1.*100%/ })).toBeVisible();
  await expect(table.getByRole("row", { name: /PO-7710\/1/ })).toContainText("pushed out 1 time");
  await page.getByRole("tab", { name: /^All open lines/ }).click();
  await expect(table.getByRole("row", { name: /PO-5300\/1/ })).toBeVisible();
  await expect(page.getByText("How good is this?")).toBeVisible();
  await expect(page.getByText(/Tested on \d+ deliveries/)).toBeVisible();
  expect(errors).toEqual([]);
});
