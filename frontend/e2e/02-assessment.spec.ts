import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

test("overriding the suggested risk needs a reason", async ({ page }) => {
  await signIn(page, "ana.buyer");
  await page.goto("/assessments");
  await page.getByRole("button", { name: "New assessment" }).click();
  const form = page.locator("section.card", { has: page.getByRole("heading", { name: "New assessment" }) });
  await form.getByLabel(/^Supplier/).selectOption({ label: "Sensorix" });
  // one dimension at 5 lifts the suggestion to at least high
  await form.getByRole("row", { name: /Operational performance/ }).locator("select").first().selectOption("5");
  const finalRisk = form.getByLabel(/Final overall risk/);
  await expect(finalRisk).toHaveValue("high");
  await finalRisk.selectOption("medium");
  const save = form.getByRole("button", { name: "Save assessment" });
  await expect(save).toBeDisabled();
  await form.getByLabel(/Why is the final risk medium/).fill("Short");
  await expect(save).toBeDisabled();
  await form.getByLabel(/Why is the final risk medium/).fill("Second source qualified last week, exposure is lower");
  await expect(save).toBeEnabled();
  await save.click();
  await expect(page.getByText("Assessment saved with final risk medium (suggested high).")).toBeVisible();
});
