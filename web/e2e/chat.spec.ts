import { expect, test } from "@playwright/test";

// The agent runs in-process on the scripted fake model (tests/e2e_app.py): it writes a Plan, ticks
// it, then answers in Markdown, with a pause before each turn.
test("a question shows live progress, then the answer in Markdown", async ({ page }) => {
  const question = `What should I pack for Lisbon? (${test.info().workerIndex}-${Date.now()})`;
  await page.goto("/chat");

  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Working \(\d+s\)/);
  await expect(task.getByTestId("task-step")).toHaveText("Updating its Plan");
  await expect(task.getByRole("list", { name: /^Plan, \d of 2 done$/ })).toContainText("Read the question");
  await expect(task.getByTestId("task-status")).toHaveText(/^Working \(\d+s\): Updating its Plan · \d of 2 done$/);

  await expect(task.getByTestId("task-status")).toHaveText(/^Done in \d+s$/, { timeout: 15_000 });
  const answer = task.getByTestId("task-answer");
  await expect(answer).toContainText("A scripted answer");
  await expect(answer).toContainText(`You asked: ${question}`);
  await expect(answer.locator("strong")).toHaveText("fake model");
  await expect(answer.locator("li")).toHaveCount(2);

  const steps = task.getByTestId("task-steps");
  await expect(steps.locator("summary")).toHaveText(/^2 steps, \d+s$/);
  await steps.locator("summary").click();
  await expect(steps.getByRole("listitem").first()).toHaveText("Updating its Plan");

  // The Task stays in the chat after a reload.
  await page.reload();
  await expect(page.getByRole("listitem", { name: question }).getByTestId("task-status")).toHaveText(/^Done in \d+s$/);
});

test("an empty question can't be sent", async ({ page }) => {
  await page.goto("/chat");
  await expect(page.getByRole("button", { name: "Ask", exact: true })).toBeDisabled();
  await page.getByRole("textbox", { name: "Ask qbot" }).fill("   ");
  await expect(page.getByRole("button", { name: "Ask", exact: true })).toBeDisabled();
});

test("a Hebrew question is on the right, as it is typed and in the chat", async ({ page }) => {
  const question = `מתי הרכבת הבאה לנתניה? ${test.info().workerIndex}-${Date.now()}`;
  await page.goto("/chat");
  const box = page.getByRole("textbox", { name: "Ask qbot" });
  await expect(box).toHaveCSS("direction", "ltr");

  await box.fill(question);
  await expect(box).toHaveCSS("direction", "rtl");
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByText(question, { exact: true })).toHaveCSS("direction", "rtl");
  await expect(task.getByTestId("task-status")).toHaveCSS("direction", "ltr");
  await expect(box).toHaveCSS("direction", "ltr");
});
