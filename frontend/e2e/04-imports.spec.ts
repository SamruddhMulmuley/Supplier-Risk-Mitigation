import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

// The e2e API runs with MAX_UPLOAD_MB=0.05 (50 KB), so a small file is enough to test the limit.
test("a file over the size limit is refused before it is read", async ({ page }) => {
  await signIn(page, "ana.buyer");
  await page.goto("/imports");
  await expect(page.getByText(/Up to \d+ KB and/)).toBeVisible();
  const big = "supplier_code,name,country,owner\n" + "SUP-X,Big file supplier,DE,\n".repeat(3000);
  await page.getByLabel("CSV or Excel file").setInputFiles({ name: "big.csv", mimeType: "text/csv", buffer: Buffer.from(big) });
  await expect(page.getByText(/big\.csv is \d+ KB; the limit is \d+ KB/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Preview" })).toBeDisabled();
});

test("preview and commit a CSV, then see it in the history", async ({ page }) => {
  await signIn(page, "ana.buyer");
  await page.goto("/imports");
  await page.getByLabel("Import entity").selectOption("suppliers");
  const csv = "supplier_code,name,country,owner\nSUP-E2E,E2E Test Supplier,DE,ana.buyer\n";
  await page.getByLabel("CSV or Excel file").setInputFiles({ name: "e2e-suppliers.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  await page.getByRole("button", { name: "Preview" }).click();
  await page.getByRole("button", { name: "Commit 1 valid row(s)" }).click();
  await expect(page.getByText(/Imported: 1 created/)).toBeVisible();
  await page.getByLabel("Filter import history").selectOption("suppliers");
  await expect(page.locator("section.card", { hasText: "Import history" }).getByText("e2e-suppliers.csv").first()).toBeVisible();
});
