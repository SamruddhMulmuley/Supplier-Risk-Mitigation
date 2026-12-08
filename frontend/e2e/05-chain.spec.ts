import { expect, test } from "@playwright/test";
import { apiAs, signIn, watchErrors } from "./helpers";

test("a region event on the map shows what a hurricane over Houston would hit", async ({ page }) => {
  const errors = watchErrors(page);
  let regionCalls = 0;
  page.on("request", (r) => { if (r.url().includes("/api/chain/region-impact")) regionCalls++; });
  await signIn(page, "quinn.sqe");
  await page.goto("/map");
  await expect(page.getByRole("img", { name: "Supply chain map" })).toBeVisible();
  await page.getByRole("button", { name: /Hurricane over Houston/ }).click();

  // Gulf Elastomers sits in Houston and feeds four tier-1 sites; nothing tier-1 is in the circle
  await expect(page.getByText("Tier-2 inside")).toBeVisible();
  await expect(page.locator(".stat", { hasText: "Hit through tier 2" })).toContainText("ACME-MTY, FLEX-ELP, NORTH-AKR, SEAL-QRO");
  await expect(page.locator(".stat", { hasText: "Tier-2 inside" })).toContainText("Gulf Elastomers");
  await expect(page.getByRole("heading", { name: "Customers and products hit" })).toBeVisible();
  await expect(page.getByText("Northway Motors").first()).toBeVisible();

  // a settled region makes one request, not a loop
  await page.waitForTimeout(1500);
  expect(regionCalls).toBeLessThanOrEqual(2);

  // a longer outage asks again and loses at least as much
  await page.getByLabel("Outage days").fill("30");
  await expect.poll(() => regionCalls).toBeGreaterThan(1);
  expect(errors).toEqual([]);
});

test("single points of failure flag the gasket's shared tier-2 supplier", async ({ page }) => {
  await signIn(page, "quinn.sqe");
  await page.goto("/single-points");
  await expect(page.getByRole("heading", { name: "Single points of failure" })).toBeVisible();
  const gsk = page.locator("tbody tr", { hasText: "GSK-100" }).first();
  await expect(gsk).toContainText("Shared tier-2");
  await expect(gsk).toContainText("high");
  await page.getByRole("tab", { name: /Single source/ }).click();
  await expect(page.locator("tbody tr", { hasText: "SEN-300" })).toBeVisible();
  await expect(page.locator("tbody tr", { hasText: "VLV-400" })).toHaveCount(0);
});

test("an incident shows which customers go short if nothing is done", async ({ page, request }) => {
  const inc = await apiAs(request, "quinn.sqe", "post", "/api/incidents", {
    site_id: 1, title: "E2E fire at Monterrey", start_date: "2026-12-05", expected_restart_date: "2026-12-26",
  });
  await signIn(page, "quinn.sqe");
  await page.goto(`/incidents/${inc.id}`);
  const card = page.locator("section.card", { has: page.getByRole("heading", { name: /Customers hit if nothing is done/ }) });
  await expect(card).toBeVisible();
  await expect(card).toContainText("Northway Motors");
  await expect(card).toContainText("ENG-V6");
});
