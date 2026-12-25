import { expect, test } from "@playwright/test";

// Conversations, on the in-process fake model (tests/e2e_app.py), whose answer to a follow-up
// names the earlier turns that reached it. "(slow)" makes the first one take a few seconds.
test("a follow-up reaches the model with the earlier turn; New chat starts another; a past conversation reopens", async ({ page }) => {
  const run = `${test.info().workerIndex}-${Date.now()}`;
  const first = `Which questionnaire? (slow) ${run}`;
  const followUp = `The audit one ${run}`;
  await page.goto("/chat");
  const ask = page.getByRole("textbox", { name: "Ask qbot" });
  const tasks = page.getByRole("list", { name: "Tasks" }).getByRole("listitem").filter({ has: page.getByTestId("task-status") });

  await ask.fill(first);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  // The first message started a Conversation, and the chat shows it alone.
  await expect(page).toHaveURL(/\?chat=[0-9a-f]+$/);
  await expect(tasks).toHaveCount(1);

  // Sent while the first is still working, the follow-up waits its turn.
  await ask.fill(followUp);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const queued = page.getByRole("listitem", { name: followUp });
  await expect(queued.getByTestId("task-status")).toHaveText(/^Waiting \(\d+s\)$/);
  await expect(queued.getByTestId("task-notice")).toHaveText("Queued: I'll take this once I've answered the last one.");

  await expect(page.getByRole("listitem", { name: first }).getByTestId("task-status")).toHaveText(/^Done in \d+s$/, { timeout: 20_000 });
  const answer = queued.getByTestId("task-answer");
  await expect(answer).toContainText(`You asked: ${followUp}`, { timeout: 15_000 });
  await expect(answer).toContainText(`Earlier in this conversation (1 turn): ${first}`);
  await expect(tasks).toHaveCount(2);
  const opened = page.url();

  // New chat: the next message starts a Conversation of its own, with no earlier turns.
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page).not.toHaveURL(/\?chat=/);
  await expect(tasks).toHaveCount(0);
  const other = `Something else ${run}`;
  await ask.fill(other);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const otherAnswer = page.getByRole("listitem", { name: other }).getByTestId("task-answer");
  await expect(otherAnswer).toContainText(`You asked: ${other}`, { timeout: 15_000 });
  await expect(otherAnswer).not.toContainText("Earlier in this conversation");
  await expect(tasks).toHaveCount(1);

  // The first Conversation is listed, and reopens with both turns.
  await page.getByText(/^Past conversations \(\d+\)$/).click();
  await page.getByRole("list", { name: "Past conversations" }).getByRole("button", { name: first }).click();
  await expect(page).toHaveURL(opened);
  await expect(tasks).toHaveCount(2);

  // Reloaded, the open Conversation stays open.
  await page.reload();
  await expect(tasks).toHaveCount(2);
  await expect(tasks.first()).toContainText(first);
});

// The list of the Conversation's Tasks is read before the follow-up is sent, and arrives after it.
test("a follow-up sent while the chat is still loading stays shown", async ({ page }) => {
  const run = `${test.info().workerIndex}-${Date.now()}`;
  const followUp = `The late one ${run}`;
  let arrive = () => {};
  const held = new Promise<void>((resolve) => (arrive = resolve));
  await page.route("**/api/tasks?conversation=*", async (route) => {
    const response = await route.fetch();
    await held;
    await route.fulfill({ response });
  });
  await page.goto("/chat");
  const ask = page.getByRole("textbox", { name: "Ask qbot" });
  const listRead = page.waitForRequest("**/api/tasks?conversation=*");
  await ask.fill(`Which list? (slow) ${run}`);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await listRead;

  await ask.fill(followUp);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const queued = page.getByRole("listitem", { name: followUp });
  await expect(queued).toBeVisible();
  const listArrived = page.waitForResponse("**/api/tasks?conversation=*");
  arrive();
  await (await listArrived).finished();
  await expect(queued.getByTestId("task-answer")).toContainText(`You asked: ${followUp}`, { timeout: 20_000 });
});
