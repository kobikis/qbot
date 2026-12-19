import { expect, test } from "@playwright/test";

test("the app serves the UI", async ({ page }) => {
  await page.goto("/");

  await expect(page).toHaveTitle("qbot");
  await expect(page.getByRole("heading", { name: "qbot" })).toBeVisible();
});
