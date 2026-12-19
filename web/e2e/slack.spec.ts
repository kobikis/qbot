import { expect, test } from "@playwright/test";

// Settings → Slack (qbot#20), against the fake Slack in tests/e2e_app.py (its Web API and a
// Socket Mode end that says hello): a token of the wrong shape is refused, the fake app's tokens
// connect, a claim code is made, and Disconnect takes it all back. The tokens are the fake's own
// (tests/support/fake_slack.py).
const BOT_TOKEN = "xoxb-fake-bot-token";
const APP_TOKEN = "xapp-1-A0FAKEAPP-1-fake-app-token";

test("the Owner sets up qbot's Slack app, makes a claim code and disconnects it", async ({ page }) => {
  await page.goto("/settings/slack");
  await expect(page.getByTestId("slack-status")).toHaveText("Not connected. qbot isn't on Slack.");
  await expect(page.getByLabel("Slack app manifest")).toHaveValue(/"socket_mode_enabled": true/);

  await page.getByLabel("Bot token").fill("not-a-token");
  await page.getByLabel("App token").fill(APP_TOKEN);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByText(/^A bot token starts with xoxb-\./)).toBeVisible();

  await page.getByLabel("Bot token").fill(BOT_TOKEN);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByTestId("slack-status")).toHaveText("Connected as @qbot in Kobi's. Claim it next: until then it answers no one.");

  await page.getByRole("button", { name: "Make a claim code" }).click();
  await expect(page.getByTestId("slack-claim")).toContainText(/DM @qbot the words claim \d{6} within 10 minutes\./);

  await page.getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByTestId("slack-status")).toHaveText("Not connected. qbot isn't on Slack.");
});
