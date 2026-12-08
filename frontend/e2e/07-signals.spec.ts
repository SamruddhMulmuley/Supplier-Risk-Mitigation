import { expect, test } from "@playwright/test";
import { signIn, watchErrors } from "./helpers";

test("triage outside alerts: dismiss one, turn the Houston hurricane into an incident", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "quinn.sqe");
  await page.goto("/signals");
  await expect(page.locator(".stat", { hasText: "New alerts" })).toContainText("5");

  // a fire nowhere near a supplier: dismiss it with a reason
  await page.getByRole("button", { name: /Warehouse fire at the Port of Rotterdam/ }).click();
  const drawer = page.getByRole("dialog");
  await expect(drawer.getByText("Nothing you buy comes from inside this area.")).toBeVisible();
  await expect(drawer.getByRole("button", { name: "Dismiss" })).toBeDisabled();
  await drawer.getByLabel("Alert note").fill("No supplier within 5,000 km");
  await drawer.getByRole("button", { name: "Dismiss" }).click();
  await expect(page.getByText("Alert dismissed.")).toBeVisible();
  await drawer.getByRole("button", { name: "Close" }).click();
  await expect(page.getByRole("button", { name: /Rotterdam/ })).toHaveCount(0);

  // no tier-1 site in Houston, but four of them buy compound from a tier-2 there
  await page.getByRole("button", { name: /Hurricane watch/ }).click();
  await expect(drawer.getByText(/Tier-2 companies inside: Gulf Elastomers/)).toBeVisible();
  await expect(drawer.getByText("Customers short if it lasts as expected")).toBeVisible();
  await drawer.getByRole("button", { name: "Open incident for 4 site(s)" }).click();
  await expect(page.getByRole("heading", { level: 1, name: /Hurricane watch/ })).toBeVisible();
  await expect(page.getByText(/Opened from outside alert WX-HOU-01/)).toBeVisible();
  expect(errors).toEqual([]);
});

test("financial health, country risk and commodity tabs explain the exposure", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "quinn.sqe");
  await page.goto("/signals");
  await page.getByRole("tab", { name: /Financial health/ }).click();
  const sx = page.locator("tbody tr", { hasText: "Sensorix" });
  await expect(sx).toContainText("Going-concern warning");
  await expect(sx).toContainText("SEN-300@PLT-B");
  await page.getByRole("tab", { name: /Country risk/ }).click();
  await expect(page.locator("tbody tr", { hasText: "Proposed 10% tariff" })).toContainText("BRK-200@PLT-A");
  await page.getByRole("tab", { name: /Commodities/ }).click();
  await expect(page.locator("tbody tr", { hasText: "EPDM rubber" }).first()).toContainText("+20.4%");
  await expect(page.locator("svg.spark")).toHaveCount(4);

  // the high-risk supplier has an action waiting for its owner
  await page.goto("/actions");
  await expect(page.getByText(/Sensorix/).first()).toBeVisible();
  await expect(page.getByText("Financial health").first()).toBeVisible();
  expect(errors).toEqual([]);
});
