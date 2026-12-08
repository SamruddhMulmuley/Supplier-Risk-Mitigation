import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import { API, signIn, watchErrors } from "./helpers";

const XLSX = fileURLToPath(new URL("./fixtures/suppliers.xlsx", import.meta.url));

test("an Excel file is imported like a CSV", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "ana.buyer");
  await page.goto("/imports");
  await page.getByLabel("Import entity").selectOption("suppliers");
  await page.getByLabel("CSV or Excel file").setInputFiles(XLSX);
  await expect(page.getByText("suppliers.xlsx")).toBeVisible();
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByText("Excel sheet “suppliers”")).toBeVisible();
  await page.getByRole("button", { name: "Commit 1 valid row(s)" }).click();
  await expect(page.getByText(/Imported: 1 created/)).toBeVisible();
  expect(errors).toEqual([]);
});

test("an analyst runs the ERP connection and sees what changed", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "raj.planner");
  await page.goto("/integrations");
  const sap = page.locator(".conn", { hasText: "SAP open purchase orders" });
  await expect(sap).toContainText("Every day at 02:00");
  // earlier tests edit purchase orders too, so at least the pushed-out delivery has changed
  await sap.getByRole("button", { name: "Run now" }).click();
  await expect(page.getByText(/SAP open purchase orders: 0 new, [1-9]\d* changed/)).toBeVisible();
  await expect(sap).toContainText(/by raj\.planner/);
  await expect(sap.getByRole("button", { name: "Edit" })).toHaveCount(0); // only approvers change settings
  expect(errors).toEqual([]);
});

test("an approver creates an API key that another system can use once shown", async ({ page, request }) => {
  const errors = watchErrors(page);
  await signIn(page, "pat.approver");
  await page.goto("/integrations");
  await page.getByRole("tab", { name: "API for other systems" }).click();
  await page.getByRole("button", { name: "New API key" }).click();
  await page.getByPlaceholder("e.g. Power BI supply dashboard").fill("E2E planning tool");
  await page.getByRole("button", { name: "Create key" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("shown only now");
  const key = await dialog.getByLabel("API key").inputValue();
  expect(key).toMatch(/^srk_/);
  await dialog.getByRole("button", { name: "Done" }).click();
  await expect(page.locator("tr", { hasText: "E2E planning tool" })).toContainText(key.slice(0, 10));

  const ok = await request.get(API + "/api/v1/shortages", { headers: { Authorization: `Bearer ${key}` } });
  expect(ok.status()).toBe(200);
  const bad = await request.get(API + "/api/v1/shortages", { headers: { Authorization: "Bearer srk_not_a_key" } });
  expect(bad.status()).toBe(401);
  expect(errors).toEqual([]);
});
