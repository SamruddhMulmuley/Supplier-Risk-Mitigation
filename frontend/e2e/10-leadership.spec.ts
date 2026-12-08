import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { signIn, watchErrors } from "./helpers";

test("leadership sees money at risk, decision outcomes, and downloads the monthly report", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "val.viewer"); // read-only users can read and download reports
  await page.goto("/home");
  await page.getByRole("link", { name: "Leadership" }).click();
  await expect(page.getByRole("heading", { name: "Leadership" })).toBeVisible();
  const rar = page.locator(".kpi", { hasText: "Revenue at risk, 28 days" });
  await expect(rar.locator(".kpi-value")).toHaveText(/^\$\d/);
  await expect(rar).toContainText("since");
  const risks = page.locator(".card", { hasText: "Top risks by revenue" });
  await expect(risks.locator("tbody tr").first()).toContainText("VLV-400");
  await expect(rar).toContainText("Margin at risk");
  // the clamp with no stock count is a data gap, not a top risk
  await expect(risks).not.toContainText("CLP-600");
  const gaps = page.locator(".card", { hasText: "Data gaps to fix" });
  await expect(gaps.locator("tbody tr").first()).toContainText("CLP-600");
  await expect(gaps).toContainText("no stock count on record");
  const outcomes = page.locator(".card", { hasText: "Did our decisions work?" });
  await expect(outcomes).toContainText("1 worked");
  await expect(outcomes).toContainText("2 fell short");
  await expect(outcomes.locator("tr", { hasText: "Pull in 300 gaskets" })).toContainText("Stock ran out at PLT-A");
  await expect(page.locator(".trend svg path.trend-line")).toHaveCount(2); // sample history + recorded

  // this month's report as PDF
  const report = page.locator(".card", { hasText: "Monthly report" });
  await expect(report.locator(".report-summary li").first()).toContainText("Revenue at risk over the next 28 days");
  const [pdf] = await Promise.all([page.waitForEvent("download"), report.getByRole("button", { name: "Download PDF" }).click()]);
  expect(pdf.suggestedFilename()).toMatch(/^supply-risk-report-\d{4}-\d{2}\.pdf$/);
  expect(readFileSync(await pdf.path()).subarray(0, 5).toString()).toBe("%PDF-");

  // last month: rebuilt from the figures recorded then, as Excel
  await report.locator("select").selectOption({ index: 1 });
  await expect(report).toContainText("Figures as recorded on");
  const [xl] = await Promise.all([page.waitForEvent("download"), report.getByRole("button", { name: "Download Excel" }).click()]);
  expect(xl.suggestedFilename()).toMatch(/^supply-risk-report-\d{4}-\d{2}\.xlsx$/);
  expect(readFileSync(await xl.path()).subarray(0, 2).toString()).toBe("PK");
  expect(errors).toEqual([]);
});

test("any table can be downloaded to Excel", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "ana.buyer");
  await page.goto("/actions");
  const table = page.locator(".content table").first();
  await table.locator("tbody tr").first().hover();
  const btn = page.getByRole("button", { name: "⤓ Excel" });
  await expect(btn).toBeVisible();
  const [xl] = await Promise.all([page.waitForEvent("download"), btn.click()]);
  expect(xl.suggestedFilename()).toMatch(/^supplier-actions-\d{4}-\d{2}-\d{2}\.xlsx$/);
  expect(readFileSync(await xl.path()).subarray(0, 2).toString()).toBe("PK");
  await expect(page.getByText(/Saved supplier-actions-.*\(\d+ rows?\)/)).toBeVisible();
  // the export is in the audit log
  await page.goto("/audit");
  await expect(page.locator("table")).toContainText("export.table");
  expect(errors).toEqual([]);
});
