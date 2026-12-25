import { expect, test } from "@playwright/test";

// An MCP server that asks the Owner to confirm a call (qbot#121), as Gmail does before a send. The
// e2e app's fake server at confirming.mcp.example asks about `post_update` (tests/e2e_app.py).
test("a server's own question is answered with one of its choices, in the chat", async ({ page }) => {
  await page.goto("/settings/connections");
  const form = page.getByRole("form", { name: "Add MCP server" });
  await form.getByLabel("Name").fill("updates");
  await form.getByLabel("Address").fill("https://confirming.mcp.example/mcp");
  await form.getByRole("button", { name: "Add" }).click();
  const card = page.getByRole("listitem", { name: "updates" });
  await card.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(card.getByTestId("connection-status")).toHaveText("Connected");

  const request = `Confirmed call: updates We moved (${Date.now()})`;
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(request);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: request });
  await expect(task.getByTestId("task-status")).toHaveText("Waiting for your approval in the Inbox", { timeout: 15_000 });
  await task.getByRole("link", { name: "Open the Inbox" }).click();
  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: request });
  await waiting.getByRole("button", { name: "Approve" }).click();

  const asked = waiting.filter({ hasText: "updates asks you to confirm post_update" });
  await expect(asked.getByTestId("proposal-detail")).toContainText("Post this update for **everyone** to see?", { timeout: 15_000 });
  await expect(asked.getByLabel("Your answer")).toHaveCount(0);
  await asked.getByRole("link", { name: request }).click();

  const question = task.getByRole("group", { name: "qbot's question" });
  await expect(question.getByRole("button")).toHaveText(["Allow once", "Always allow this tool", "Don't allow", "Reject"]);
  await expect(question.getByText("Or write your own answer below.")).toHaveCount(0);
  await question.getByRole("button", { name: "Allow once" }).click();
  await expect(task.getByTestId("task-answer")).toContainText("Told: updates answered post_update.", { timeout: 15_000 });
});
