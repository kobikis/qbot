import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

// To-dos (qbot#13, ported from software-factory #263, #270). The e2e app's fake model answers
// "action items: a | b due YYYY-MM-DD" by calling add_todo for each (tests/support/todo_scripts.py).
// The server is shared with other specs: find to-dos by their words.

function todoRow(page: Page, list: "Open to-dos" | "Snoozed to-dos" | "Done to-dos", text: string) {
  return page.getByRole("list", { name: list }).getByRole("listitem").filter({ hasText: text });
}

async function ask(page: Page, text: string) {
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(text);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
}

async function openTodos(page: Page) {
  await page.goto("/todos");
  await expect(page.getByRole("form", { name: "New to-do" })).toBeVisible();
}

test("qbot adds the action items it finds as to-dos, says so under its answer, and names its Task", async ({ page }) => {
  const run = randomUUID();
  const question = `action items: Reply to Dana ${run} due 2030-01-15 | Read https://example.com/${run}`;
  await page.goto("/chat");

  await ask(page, question);

  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in \d+s$/, { timeout: 15_000 });
  await expect(task.getByTestId("task-answer")).toHaveText("Here are your action items.");
  await expect(task.getByRole("list", { name: "What qbot did" }).getByRole("listitem")).toHaveText(["Added 1 to-do (due 2030-01-15).", "Added 1 to-do."]);

  await openTodos(page);
  const reply = todoRow(page, "Open to-dos", `Reply to Dana ${run}`);
  await expect(reply).toContainText("due 2030-01-15");
  await expect(reply).toContainText("from qbot: “action items: Reply to Dana");
  // Words that may come from mail are plain text: a link in them is never made clickable.
  const read = todoRow(page, "Open to-dos", `https://example.com/${run}`);
  await expect(read).toBeVisible();
  await expect(read.getByRole("link")).toHaveCount(0);
});

test("the Owner adds a to-do on the To-dos page, snoozes it, marks it done and deletes it", async ({ page }) => {
  const text = `Book the dentist ${randomUUID()}`;
  await openTodos(page);
  const form = page.getByRole("form", { name: "New to-do" });

  await form.getByLabel("To-do").fill(text);
  await form.getByLabel("Due").fill("2030-12-30");
  await form.getByRole("button", { name: "Add to-do" }).click();

  const open = todoRow(page, "Open to-dos", text);
  await expect(open).toContainText("due 2030-12-30");
  await expect(open).toContainText("added via the web");
  await expect(form.getByLabel("To-do")).toHaveValue("");

  await open.getByRole("button", { name: "Snooze until tomorrow" }).click();
  const snoozed = todoRow(page, "Snoozed to-dos", text);
  await expect(snoozed).toContainText(/snoozed until \d{4}-\d{2}-\d{2}/);
  await expect(open).toHaveCount(0);

  await snoozed.getByRole("button", { name: "Done" }).click();
  const done = todoRow(page, "Done to-dos", text);
  await expect(done).toBeVisible();
  await expect(snoozed).toHaveCount(0);

  await done.getByRole("button", { name: "Delete" }).click();
  await expect(done).toHaveCount(0);
});

test("`todo … friday` in the chat adds a to-do due that day without asking qbot, and `todos` lists it", async ({ page }) => {
  const text = `Call the bank ${randomUUID()}`;
  await page.goto("/chat");

  await ask(page, `todo ${text} Friday`);

  await expect(page.getByRole("textbox", { name: "Ask qbot" })).toHaveValue("");
  const reply = page.getByTestId("command-reply");
  await expect(reply).toHaveText(new RegExp(`^Added to-do #\\d+: ${text} \\(due \\d{4}-\\d{2}-\\d{2}\\)$`));
  await expect(page.getByRole("listitem", { name: `todo ${text} Friday` })).toHaveCount(0);

  await ask(page, "todos");
  await expect(reply).toContainText(/^To-dos \(\d+ open\):/);
  await expect(reply).toContainText(text);

  await page.getByRole("status", { name: "qbot's reply" }).getByRole("link", { name: "To-dos" }).click();
  await expect(todoRow(page, "Open to-dos", text)).toContainText("due");
  const form = page.getByRole("form", { name: "New to-do" });
  await form.getByLabel("To-do").fill(text.toUpperCase());
  await form.getByRole("button", { name: "Add to-do" }).click();
  await expect(form.getByRole("alert")).toContainText("That's already on your to-do list");
});
