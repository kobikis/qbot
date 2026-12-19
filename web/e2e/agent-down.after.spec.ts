import { expect, test } from "@playwright/test";

// "(agent down)" makes the e2e app's agent unable to start for a few seconds, as when Docker
// Desktop stops (tests/e2e_app.py). The Task waits, the banner says why, then it is answered.
test("while qbot's agent is down a question waits, the banner says why, then it is answered", async ({ page }) => {
  const question = `What's the weather in Porto? (agent down) ${Date.now()}`;
  await page.goto("/chat");

  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Waiting \(\d+s\)$/);
  // The question started a Conversation, which the chat's address now opens.
  await expect(page).toHaveURL(/\?chat=/);
  const conversation = page.url();
  await expect(task.getByTestId("task-notice")).toHaveText("qbot's agent is restarting; I'll answer as soon as it's back.");

  // A page that needs no model still works, and the banner says what's wrong.
  await page.goto("/settings");
  const banner = page.getByRole("status", { name: "qbot's agent is down" });
  await expect(banner).toContainText("Docker isn't running, so qbot's agent can't start. Start Docker Desktop.");
  await expect(banner).toContainText("1 Task waits until it's back.");
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();

  await page.goto(conversation);
  const again = page.getByRole("listitem", { name: question });
  await expect(again.getByTestId("task-status")).toHaveText(/^Done in \d+s$/, { timeout: 20_000 });
  await expect(again.getByTestId("task-answer")).toContainText("A scripted answer");
  await expect(again.getByTestId("task-notice")).toHaveCount(0);
  await expect(banner).toHaveCount(0, { timeout: 5_000 });
});
