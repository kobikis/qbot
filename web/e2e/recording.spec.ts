import { expect, test } from "@playwright/test";

// Chromium's own fake microphone; the words come from the e2e app's fake (tests/e2e_app.py).
test.use({
  permissions: ["microphone"],
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
});

test("a recording's words land in the question box, for the Owner to send", async ({ page }) => {
  await page.goto("/chat");
  const box = page.getByRole("textbox", { name: "Ask qbot" });
  await box.fill("For the trip:");

  await page.getByRole("button", { name: "Record" }).click();
  await page.getByRole("button", { name: /^Stop/ }).click();

  await expect(box).toHaveValue("For the trip: What should I pack for Lisbon?");
  await expect(box).toBeFocused();
  await expect(page.getByRole("button", { name: "Record" })).toBeEnabled();
});
