import { expect, test } from "@playwright/test";
import { signIn, watchErrors } from "./helpers";

test("demo picker signs a user in", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: /Ana/ }).click();
  await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
  await expect(page.getByLabel("Demo user")).toHaveValue("ana.buyer");
});

test("every page opens without errors", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "ana.buyer");
  await page.goto("/home");
  const pages: [string, RegExp][] = [
    ["Assistant", /assistant/i],
    ["Approvals", /approvals/i],
    ["Leadership", /leadership/i],
    ["Integrations", /integrations/i],
    ["Daily Exceptions", /exceptions/i],
    ["Incidents", /incidents/i],
    ["Decisions", /decisions/i],
    ["Suppliers", /suppliers/i],
    ["Supplier Responses", /supplier responses/i],
    ["Parts & Sources", /parts/i],
    ["Backup Readiness", /readiness/i],
    ["Assessments", /assessments/i],
    ["Supply Chain Map", /supply chain map/i],
    ["Single Points", /single points/i],
    ["Containment", /containment/i],
    ["Corrective Actions", /corrective actions/i],
    ["Outside Signals", /outside signals/i],
    ["Planning Ahead", /planning ahead/i],
    ["Supplier Actions", /supplier actions/i],
    ["Imports", /imports/i],
    ["Audit Log", /audit log/i],
  ];
  for (const [link, heading] of pages) {
    await page.getByRole("navigation").getByRole("link", { name: new RegExp(`^${link.replace(/[&]/g, "\\&")}`) }).click();
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
  }
  expect(errors).toEqual([]);
});

test("search palette jumps to a supplier", async ({ page }) => {
  await signIn(page, "ana.buyer");
  await page.goto("/home");
  await page.keyboard.press("ControlOrMeta+k");
  await page.getByRole("dialog", { name: "Search" }).getByLabel("Search").fill("sensorix");
  await expect(page.getByRole("dialog", { name: "Search" }).getByText("Sensorix").first()).toBeVisible();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/suppliers\/\d+/);
  await expect(page.getByRole("heading", { level: 1, name: /Sensorix/ })).toBeVisible();
});

test("a viewer cannot change anything", async ({ page }) => {
  await signIn(page, "val.viewer");
  await page.goto("/actions");
  await expect(page.getByText(/viewing read-only/)).toBeVisible();
  await expect(page.getByRole("button", { name: "+ New action" })).toHaveCount(0);
  await page.goto("/imports");
  await expect(page.getByText("Viewers cannot import.")).toBeVisible();
});
