import { expect, test } from "@playwright/test";
import { signIn, watchErrors } from "./helpers";

test("a buyer sends a portal link and the supplier gives a new date that reaches the buyer", async ({ page, context }) => {
  const errors = watchErrors(page);
  await signIn(page, "ana.buyer");
  await page.goto("/suppliers");
  await page.getByRole("link", { name: "Acme Seals & Stampings" }).first().click();
  const card = page.locator(".card", { has: page.getByRole("heading", { name: "Supplier portal" }) });
  await expect(card).toContainText("orders@acme-seals.example");
  await expect(card).toContainText("PO-4470/1");
  await card.getByRole("button", { name: "New portal link" }).click();
  await page.getByPlaceholder("Planning team inbox").fill("Planning inbox");
  await page.getByRole("button", { name: "Create link" }).click();
  await expect(page.getByText("It is shown only now")).toBeVisible();
  const url = await page.getByLabel("Portal link").inputValue();
  const token = url.split("#t=")[1];
  expect(token.length).toBeGreaterThan(30);
  await page.getByRole("button", { name: "Close" }).click();
  await expect(card.locator("tr", { hasText: "Planning inbox" })).toContainText("active");

  // the supplier opens the link in a browser with no internal identity
  const supplier = await context.newPage();
  const supErrors = watchErrors(supplier);
  await supplier.addInitScript(() => localStorage.removeItem("demoUser"));
  await supplier.goto(`/portal#t=${token}`);
  await expect(supplier.getByRole("heading", { name: "Acme Seals & Stampings" })).toBeVisible();
  await expect(supplier).toHaveURL(/\/portal$/); // the token is taken out of the address bar
  await expect(supplier.getByText("2 lines need your answer.")).toBeVisible();
  await expect(supplier.getByRole("navigation", { name: /main/i })).toHaveCount(0);
  const line = supplier.locator(".portal-line", { hasText: "PO-4470/1" });
  await expect(line).toContainText("this date has passed");
  await line.getByRole("button", { name: "Give a new date" }).click();
  await line.locator("input[type=date]").fill("2026-12-09");
  await line.getByPlaceholder(/press repair/).fill("Press repair, parts arrive Monday");
  await line.getByRole("button", { name: "Send" }).click();
  await expect(supplier.getByText("New date sent for PO-4470/1")).toBeVisible();
  await expect(supplier.locator(".portal-line", { hasText: "PO-4470/1" })).toContainText("confirmed");
  await supplier.locator(".portal-line", { hasText: "PO-4512/1" }).getByRole("button", { name: /^Confirm/ }).click();
  await expect(supplier.getByText(/PO-4512\/1 confirmed/)).toBeVisible();
  expect(supErrors).toEqual([]);

  // back at the buyer: the answer is waiting to be entered in the ERP
  await page.goto("/supplier-responses");
  const row = page.locator("tr", { hasText: "PO-4470/1" });
  await expect(row).toContainText("Press repair, parts arrive Monday");
  await expect(row).toContainText("in step");
  await row.getByRole("button", { name: "Entered in ERP" }).click();
  await expect(page.getByText("PO-4470/1 marked as entered in the ERP")).toBeVisible();
  await expect(page.locator("tr", { hasText: "PO-4470/1" })).toHaveCount(0);

  // Acme no longer owes anything; the link can be revoked and stops working
  await page.getByRole("tab", { name: "Chasing" }).click();
  await expect(page.locator(".chase-supplier", { hasText: "Acme" })).toHaveCount(0);
  await page.goto("/suppliers");
  await page.getByRole("link", { name: "Acme Seals & Stampings" }).first().click();
  await card.locator("tr", { hasText: "Planning inbox" }).getByRole("button", { name: "Revoke" }).click();
  await expect(card.locator("tr", { hasText: "Planning inbox" })).toContainText("revoked");
  await supplier.reload();
  await expect(supplier.getByText(/not valid or has expired/)).toBeVisible();
  expect(errors).toEqual([]);
});

test("chasing, escalation and reviewing a capacity survey", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "quinn.sqe");
  await page.goto("/supplier-responses");
  await page.getByRole("tab", { name: "Chasing" }).click();
  const sen = page.locator(".chase-supplier", { hasText: "Sensorix" });
  await expect(sen.locator("tr", { hasText: "PO-8800/1" })).toContainText("3 reminders");
  await expect(page.locator(".stat", { hasText: "Escalated to the buyer" })).toContainText("1");
  await page.getByRole("button", { name: /Write 2 to outbox/ }).click();
  await expect(page.getByText("2 reminder(s) written to the outbox")).toBeVisible();
  await page.locator("tr.clickable", { hasText: "Sensorix" }).first().click();
  await expect(page.locator(".mail-body")).toContainText("PO-8800/1");
  await page.getByRole("button", { name: "Close" }).click();

  // the buyer's action to call the supplier
  await page.goto("/actions");
  await expect(page.getByText("No answer from Sensorix on PO-8800/1 after 3 reminders")).toBeVisible();

  await page.goto("/supplier-responses");
  await page.getByRole("tab", { name: /Surveys/ }).click();
  await page.locator("tr", { hasText: "Northline Gaskets" }).click();
  const drawer = page.locator(".drawer");
  await expect(drawer).toContainText("Quotes 12 d, but orders have taken");
  await expect(drawer).toContainText("Could cover 57%");
  await drawer.getByLabel("Site for Lakeshore Polymers").selectOption({ label: "NORTH-AKR" });
  await drawer.getByRole("button", { name: "Add as tier-2" }).click();
  await expect(page.getByText("Lakeshore Polymers added to the supply chain map as unverified")).toBeVisible();
  await expect(drawer.locator("tr", { hasText: "Lakeshore Polymers" })).toContainText("on file");
  await drawer.getByPlaceholder("What you agreed or will follow up").fill("Asked for a second mixer date");
  await drawer.getByRole("button", { name: "Mark reviewed" }).click();
  await expect(page.getByText("Survey marked as reviewed")).toBeVisible();
  await expect(drawer).toContainText("Asked for a second mixer date");
  expect(errors).toEqual([]);
});
