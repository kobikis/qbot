import { expect, test, type Page } from "@playwright/test";

// A question starting "Send a message:" makes the fake model call `send_message`, a test tool
// marked for approval (tests/e2e_app.py): the Task waits, its Proposal waits in the Inbox, and
// the answer says what the Owner decided.
async function propose(page: Page, words: string) {
  const question = `Send a message: ${words}`;
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText("Waiting for your approval in the Inbox", { timeout: 15_000 });
  await task.getByRole("link", { name: "Open the Inbox" }).click();
  await expect(page).toHaveURL(/\/inbox$/);
  return question;
}

test("an approved Proposal runs, and its Task answers", async ({ page }) => {
  const words = `<b>Running late</b> (${test.info().workerIndex}-${Date.now()})`;
  const question = await propose(page, words);

  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: words });
  await expect(waiting.getByText("Message", { exact: true })).toBeVisible();
  await expect(waiting.getByText("Send a message to Dana")).toBeVisible();
  // Exactly what would happen, as plain text: the markup is shown, not rendered.
  await expect(waiting.getByTestId("proposal-detail")).toHaveText(words);
  await expect(waiting.locator("b")).toHaveCount(0);
  await expect(waiting.getByRole("link", { name: question })).toBeVisible();

  await waiting.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Approved", { exact: true }).first()).toBeVisible();
  const decided = page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: words });
  await expect(decided.getByRole("status")).toHaveText(/^Approved /);
  await expect(decided.getByRole("button")).toHaveCount(0);

  await decided.getByRole("link", { name: question }).click();
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(task.getByTestId("task-answer")).toHaveText("Approved: Sent to Dana.");
  await expect(task.getByRole("list", { name: "What qbot did" })).toHaveText("Sent 1 message to Dana.");
});

test("a rejected Proposal doesn't run, and qbot is told", async ({ page }) => {
  const words = `Start without me (${test.info().workerIndex}-${Date.now()})`;
  const question = await propose(page, words);

  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: words });
  await waiting.getByRole("button", { name: "Reject" }).click();
  const decided = page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: words });
  await expect(decided.getByRole("status")).toHaveText(/^Rejected /);

  // The link opens the Task's Conversation in the chat.
  await decided.getByRole("link", { name: question }).click();
  await expect(page).toHaveURL(/\/chat\?chat=[0-9a-f]+$/);
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(task.getByTestId("task-answer")).toContainText("Rejected: User rejected the tool call for send_message");
  await expect(task.getByRole("list", { name: "What qbot did" })).toHaveCount(0);
});
