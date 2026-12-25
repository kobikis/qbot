import { expect, test } from "@playwright/test";

// A Reply (qbot#58) against the e2e app's fake Gmail (tests/e2e_app.py): a connection at
// gmailmcp.googleapis.com lists reply and create_draft, at Ask. "Draft a reply: <body>" makes the
// fake model call propose_reply with that body; the Owner edits it in the Inbox, then Sends it.
test("a Reply's body is edited in the Inbox, then sent", async ({ page }) => {
  await page.goto("/settings/connections");
  const form = page.getByRole("form", { name: "Add MCP server" });
  await form.getByLabel("Name").fill("gmail");
  await form.getByLabel("Address").fill("https://gmailmcp.googleapis.com/mcp");
  await form.getByRole("button", { name: "Add" }).click();
  const card = page.getByRole("listitem", { name: "gmail" });
  await card.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(card.getByTestId("connection-status")).toHaveText("Connected");

  const draft = `Thursday works (${Date.now()})`;
  const question = `Draft a reply: ${draft}`;
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText("Waiting for your approval in the Inbox", { timeout: 15_000 });
  await task.getByRole("link", { name: "Open the Inbox" }).click();

  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: question });
  await expect(waiting.getByText("Reply to Dana <dana@example.com>: Re: Lunch")).toBeVisible();
  await expect(waiting.getByTestId("proposal-detail")).toContainText("Answers message: message-1");
  await expect(waiting.getByTestId("proposal-detail")).toContainText("Subject: Re: Lunch");
  const body = waiting.getByLabel("Body");
  await expect(body).toHaveValue(draft);
  await body.fill("Thursday is great, see you at noon.");
  await expect(waiting.getByRole("button", { name: "Save as draft" })).toBeVisible();
  await waiting.getByRole("button", { name: "Send" }).click();

  const decided = page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: question });
  await expect(decided.getByRole("status")).toHaveText(/^Approved \(Send\)/);
  await expect(decided.getByTestId("proposal-edit")).toHaveText("Thursday is great, see you at noon.");
  await decided.getByRole("link", { name: question }).click();
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(task.getByTestId("task-answer")).toHaveText(
    "Approved: Sent the reply to Dana <dana@example.com>. The Owner edited it before sending.",
  );
  await expect(task.getByRole("list", { name: "What qbot did" })).toHaveText("Sent your reply to Dana <dana@example.com>: Re: Lunch");
});
