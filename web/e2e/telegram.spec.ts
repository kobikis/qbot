import { expect, test } from "@playwright/test";

// Settings → Telegram (qbot#21), against the fake Telegram Bot API in tests/e2e_app.py: a token
// Telegram doesn't know is refused, the fake bot's token connects, a pairing code is made, and
// Disconnect takes it all back. The token is the fake's own (tests/support/fake_telegram.py).
const FAKE_TOKEN = "7000000001:AAfake-qbot-bot-token-0123456789abcdefgh";

test("the Owner connects the bot, makes a pairing code and disconnects it", async ({ page }) => {
  await page.goto("/settings/telegram");
  await expect(page.getByTestId("telegram-status")).toHaveText("Not connected. qbot isn't on Telegram.");

  await page.getByLabel("Bot token").fill("7000000002:AAfake-revoked-bot-token-0123456789abcd");
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByText(/^Telegram doesn't recognise this token/)).toBeVisible();

  await page.getByLabel("Bot token").fill(FAKE_TOKEN);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByTestId("telegram-status")).toHaveText("Connected as @kobi_qbot_bot. Pair it with you next: until then it answers no one.");

  await page.getByRole("button", { name: "Make a pairing code" }).click();
  await expect(page.getByTestId("telegram-pairing")).toContainText(/Send \/pair [A-Z2-9]{4}-[A-Z2-9]{4} to @kobi_qbot_bot within 10 minutes\./);

  await page.getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByTestId("telegram-status")).toHaveText("Not connected. qbot isn't on Telegram.");
});
