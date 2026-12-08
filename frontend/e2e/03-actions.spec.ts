import { expect, test } from "@playwright/test";
import { apiAs, signIn } from "./helpers";

test("search, complete an action, and find it in the audit log", async ({ page, request }) => {
  await signIn(page, "ana.buyer");
  await page.goto("/actions");
  await page.getByRole("tab", { name: /All open/ }).click();
  await page.getByLabel("Search actions").fill("sensorix");
  const rows = page.locator("table.actions-table tbody tr");
  await expect(rows.first()).toContainText(/Sensorix/);
  const n = (await apiAs(request, "ana.buyer", "get", "/api/actions?q=sensorix")).total;
  await expect(rows).toHaveCount(n);

  // corrective-action stages close themselves (they show "Open" instead of "Done")
  await rows.filter({ has: page.getByRole("button", { name: "Done" }) }).first().getByRole("button", { name: "Done" }).click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("What was done").fill("Handled by e2e check");
  await modal.getByRole("button", { name: "Mark done" }).click();
  await expect(page.getByText("Action closed.")).toBeVisible();
  await expect(rows).toHaveCount(n - 1);

  await page.goto("/audit");
  await page.getByLabel("Search the audit log").fill("handled by e2e");
  await expect(page.locator("table tbody tr")).toHaveCount(1);
  await expect(page.locator("table tbody tr").first()).toContainText("complete");
});

test("long lists are paged on the server", async ({ page, request }) => {
  for (let i = 0; i < 30; i++)
    await apiAs(request, "ana.buyer", "post", "/api/actions", { supplier_id: 1, title: `Paging check item ${i}`, owner: "ana.buyer", due_date: "2027-01-15" });
  const total = (await apiAs(request, "ana.buyer", "get", "/api/actions?owner=ana.buyer")).total;
  await signIn(page, "ana.buyer");
  await page.goto("/actions");
  const pager = page.getByRole("navigation", { name: "Pages" });
  await expect(pager).toContainText(`1–25 of ${total}`);
  await expect(page.locator("table.actions-table tbody tr")).toHaveCount(25);
  await pager.getByRole("button", { name: "Next page" }).click();
  await expect(pager).toContainText(`26–${Math.min(50, total)} of ${total}`);
  await expect(pager.getByRole("button", { name: "Previous page" })).toBeEnabled();
  // searching starts again from the first page
  await page.getByLabel("Search actions").fill("paging check");
  await expect(pager).toContainText("1–25 of 30");
});
