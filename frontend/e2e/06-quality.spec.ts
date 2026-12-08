import { expect, test } from "@playwright/test";
import { signIn, watchErrors } from "./helpers";

test("contain suspect lots, see what the hold does, disposition, and raise a corrective action", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "quinn.sqe");
  await page.goto("/containments");
  await page.getByRole("button", { name: "+ New containment" }).click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("Part").selectOption({ label: "GSK-100 — Cylinder head gasket" });
  await modal.getByLabel("Supplier site").selectOption({ label: "ACME-MTY — Acme Seals & Stampings" });
  await modal.getByLabel("Problem").fill("Gasket leak at the sealing bead");
  // the two newest lots (seeded weekly from the demo date)
  const lots = modal.locator(".lot-chip");
  await lots.nth(0).click();
  await lots.nth(1).click();
  await modal.getByRole("button", { name: "Open and hold suspect stock" }).click();

  await expect(page.getByRole("heading", { level: 1, name: /CN-0001/ })).toBeVisible();
  await expect(page.locator(".stat", { hasText: "Held" })).toContainText("600");
  await expect(page.getByText("Customers short because of the hold at PLT-A")).toBeVisible();
  await expect(page.getByText(/Already built: 300 suspect units/)).toBeVisible();

  // scrap the lot that is partly used
  const row = page.locator("tbody tr", { hasText: "200" }).filter({ has: page.getByRole("button", { name: "Disposition" }) }).first();
  await row.getByRole("button", { name: "Disposition" }).click();
  await page.getByRole("dialog").getByRole("tab", { name: "Scrap", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Save disposition" }).click();
  await expect(page.locator("tbody tr", { hasText: "scrap" })).toBeVisible();

  await page.getByRole("button", { name: "Raise corrective action (SCAR)" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Issue SCAR" }).click();
  await expect(page.getByRole("heading", { level: 1, name: /SCAR-0003/ })).toBeVisible();
  await page.getByLabel("Containment response").fill("100% leak test on stock at Monterrey and in transit");
  await page.getByRole("button", { name: "Accept and move on" }).click();
  await expect(page.getByText("Response accepted.")).toBeVisible();
  await expect(page.locator(".step.current")).toContainText("Root cause");
  expect(errors).toEqual([]);
});

test("closing a corrective action against the data needs an approver", async ({ page }) => {
  await signIn(page, "quinn.sqe");
  await page.goto("/corrective-actions");
  await expect(page.locator("tbody tr", { hasText: "SCAR-0001" })).toContainText("overdue");
  await page.getByRole("link", { name: "SCAR-0002" }).click();
  await expect(page.getByText("not effective", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Effective: close it" })).toBeDisabled();
  await page.getByLabel("Verification note").fill("Flash still found on two lots after the die change");
  await page.getByRole("button", { name: "Not effective: back to root cause" }).click();
  await expect(page.locator(".step.current")).toContainText("Root cause");
});
