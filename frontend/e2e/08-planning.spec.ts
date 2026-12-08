import { expect, test } from "@playwright/test";
import { signIn, watchErrors } from "./helpers";

test("stress test the suppliers, save the run, and see where buffers and second sources are needed", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "quinn.sqe");
  await page.goto("/planning");
  await page.getByRole("button", { name: /Run stress test/ }).click();
  const first = page.locator("tbody tr").first();
  await expect(first).toContainText("Flexline Hose");
  await expect(first).toContainText("HSE-500@PLT-B");
  await expect(page.locator(".stat", { hasText: "All at once" })).toContainText("$");
  await page.getByLabel("Run name").fill("Top suppliers, two weeks");
  await page.getByRole("button", { name: "Save run" }).click();
  await expect(page.getByText("Stress test saved.")).toBeVisible();
  await expect(page.locator("tr", { hasText: "Top suppliers, two weeks" })).toContainText("Flexline Hose");

  // a tier-2 company hidden behind four suppliers is the biggest single risk
  await page.getByRole("tab", { name: "Tier-2 companies", exact: true }).click();
  await page.getByRole("button", { name: /Run stress test/ }).click();
  await expect(page.locator("tbody tr").first()).toContainText("Gulf Elastomers");

  await page.getByRole("tab", { name: "Safety stock" }).click();
  const gsk = page.locator("tbody tr", { hasText: "GSK-100 @ PLT-A" });
  await expect(gsk).toContainText("same tier-2 company");
  await expect(gsk).toContainText("below");

  await page.getByRole("tab", { name: "Dual sourcing" }).click();
  const top = page.locator(".dual-row").first();
  await expect(top).toContainText("SEN-300");
  await expect(top).toContainText("relies on the same tier-2 company");
  expect(errors).toEqual([]);
});

test("replay the Nashville tornado with the date the plant really restarted", async ({ page }) => {
  const errors = watchErrors(page);
  await signIn(page, "quinn.sqe");
  await page.goto("/planning");
  await page.getByRole("tab", { name: "Replay past incidents" }).click();
  await page.locator("tr", { hasText: "Tornado damage" }).getByRole("link", { name: "Replay" }).click();
  await expect(page.getByRole("heading", { level: 1, name: /Replay: Tornado damage/ })).toBeVisible();
  await expect(page.locator(".stat", { hasText: "Restart against plan" })).toContainText("+6 d");
  await expect(page.getByText(/leaves 800 short at the peak, against 600 planned/).first()).toBeVisible();
  // had it restarted on time, the plan would have worked as planned
  const input = page.getByLabel("Actual restart PV-NSH");
  const planned = await page.locator("tbody tr", { hasText: "PV-NSH" }).locator("td").nth(1).innerText();
  expect(planned).toContain("Nov");
  const [y, m, d] = (await input.inputValue()).split("-").map(Number);
  await input.fill(new Date(Date.UTC(y, m - 1, d - 6)).toISOString().slice(0, 10));
  await page.getByRole("button", { name: "Save and replay" }).click();
  await expect(page.getByText("Actual restart saved. Replay updated.")).toBeVisible();
  await expect(page.getByText(/did as planned: 600 short at the peak/).first()).toBeVisible();
  expect(errors).toEqual([]);
});
