import { expect, test, type Page } from "@playwright/test";

// "Ask me: <question> | <answer>…" makes the fake model call `ask_owner` (tests/support/
// question_scripts.py, qbot#116): the Task waits with the question, and answers with what the
// Owner said.
async function asked(page: Page) {
  const question = `Which hotel (${test.info().workerIndex}-${Date.now()})?`;
  const request = `Ask me: ${question} | Sea View | Old Town`;
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(request);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: request });
  await expect(task.getByTestId("task-status")).toHaveText("Waiting for your answer", { timeout: 15_000 });
  await expect(task.getByRole("group", { name: "qbot's question" }).getByText(question)).toBeVisible();
  return { task, question };
}

test("a suggested answer lets the Task carry on", async ({ page }) => {
  const { task } = await asked(page);

  await task.getByRole("button", { name: "Old Town" }).click();

  await expect(task.getByTestId("task-answer")).toHaveText("Approved: The Owner answered: Old Town", { timeout: 15_000 });
  await expect(task.getByRole("group", { name: "qbot's question" })).toHaveCount(0);
});

test("the next message in the chat is the answer, in the same Task", async ({ page }) => {
  const { task } = await asked(page);

  await page.getByPlaceholder("Write your answer to qbot's question").fill("The cheaper one");
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  await expect(task.getByTestId("task-answer")).toHaveText("Approved: The Owner answered: The cheaper one", { timeout: 15_000 });
  await expect(page.getByRole("list", { name: "Tasks" }).getByTestId("task-status")).toHaveCount(1);
});

test("a question is answered in the Inbox", async ({ page }) => {
  const { question } = await asked(page);
  await page.goto("/inbox");

  const waiting = page.getByRole("listitem", { name: question });
  await waiting.getByLabel("Your answer").fill("Neither");
  await waiting.getByRole("button", { name: "Answer", exact: true }).click();

  await expect(waiting.getByTestId("question-answer")).toHaveText("Neither");
  await expect(waiting.getByRole("status")).toHaveText(/^Answered /);
});
