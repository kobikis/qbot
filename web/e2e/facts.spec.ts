import { expect, test, type Page } from "@playwright/test";

// The Owner's Facts (qbot#11). They are one list for the whole app, so these tests run one after
// another. The fake model (tests/support/fact_scripts.py) answers "Show my facts" with the end
// of its system prompt from the Facts on, and calls `propose_fact` for "Propose a fact: …".
test.describe.configure({ mode: "serial" });

const PRIVACY = "Facts go with every question and can end up in web searches and MCP calls, so don't put secrets or sensitive details there; keep those in Notes.";

function facts(page: Page) {
  return page.getByRole("list", { name: "Facts" }).getByRole("listitem");
}

async function ask(page: Page, text: string) {
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(text);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
}

async function forgetAll(page: Page) {
  await page.goto("/settings/facts");
  // Once they are read: the list, or that there are none.
  await expect(page.getByText("No facts yet.").or(page.getByRole("list", { name: "Facts" }))).toBeVisible();
  while ((await facts(page).count()) > 0) {
    const before = await facts(page).count();
    await page.getByRole("button", { name: "Delete fact 1" }).click();
    await expect(facts(page)).toHaveCount(before - 1);
  }
}

test("the Owner writes Facts in Settings and the chat, and every Task gets them last", async ({ page }) => {
  await forgetAll(page);
  await expect(page.getByText("No facts yet.")).toBeVisible();
  await expect(page.getByText(PRIVACY)).toBeVisible();

  const form = page.getByRole("form", { name: "Add a fact" });
  for (const fact of ["My manager is Dana", "Answer in Hebrew", "Prices in ILS too"]) {
    await form.getByLabel("New fact").fill(fact);
    await form.getByRole("button", { name: "Add fact" }).click();
    await expect(facts(page).filter({ hasText: fact })).toHaveCount(1);
  }
  await expect(form.getByLabel("New fact")).toHaveValue("");
  await page.getByRole("button", { name: "Move fact 3 up" }).click();
  await expect(facts(page)).toHaveText([/My manager is Dana/, /Prices in ILS too/, /Answer in Hebrew/]);
  await page.getByRole("button", { name: "Edit fact 1" }).click();
  await page.getByRole("textbox", { name: "Fact 1" }).fill("My manager is Dana Levi");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(facts(page).first()).toContainText("My manager is Dana Levi");
  await page.getByRole("button", { name: "Delete fact 2" }).click();
  await expect(facts(page)).toHaveText([/My manager is Dana Levi/, /Answer in Hebrew/]);

  // In the chat: `remember` adds one with no Task and opens Settings → Facts; `facts` too.
  await page.goto("/chat");
  await ask(page, "remember The cabin is in Metula");
  await expect(page.getByText("Remembered: The cabin is in Metula (fact 3)", { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/settings\/facts$/);
  await expect(facts(page)).toHaveText([/My manager is Dana Levi/, /Answer in Hebrew/, /The cabin is in Metula/]);
  await page.goto("/chat");
  await expect(page.getByRole("listitem", { name: "remember The cabin is in Metula" })).toHaveCount(0);
  await ask(page, "facts");
  await expect(page.getByText("Facts (3 of 50), sent with every question:", { exact: true })).toBeVisible();
  await expect(page).toHaveURL(/\/settings\/facts$/);
  await page.goto("/chat");
  await ask(page, "remember");
  await expect(page.getByText('Say what to remember: "remember <fact>".', { exact: true })).toBeVisible();

  // Every Task gets them, in order, after qbot's rules.
  const question = `Show my facts (${Date.now()})`;
  await ask(page, question);
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(task.getByTestId("task-answer")).toContainText("Follow them unless they conflict with the rules above");
  await expect(task.getByTestId("task-answer").getByRole("listitem")).toHaveText(["My manager is Dana Levi", "Answer in Hebrew", "The cabin is in Metula"]);

  // `forget fact N` removes one; the next Task no longer gets it.
  await ask(page, "forget fact 1");
  await expect(page.getByText("Forgot fact 1: My manager is Dana Levi", { exact: true })).toBeVisible();
  await page.goto("/chat");
  const next = `Show my facts again (${Date.now()})`;
  await ask(page, next);
  const nextTask = page.getByRole("listitem", { name: next });
  await expect(nextTask.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(nextTask.getByTestId("task-answer").getByRole("listitem")).toHaveText(["Answer in Hebrew", "The cabin is in Metula"]);
});

test("qbot proposes a Fact; Remember in the Inbox keeps it", async ({ page }) => {
  await forgetAll(page);
  const words = `Flights from TLV (${Date.now()})`;
  const question = `Propose a fact: ${words}`;
  await page.goto("/chat");
  await ask(page, question);
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText("Waiting for your approval in the Inbox", { timeout: 15_000 });
  await task.getByRole("link", { name: "Open the Inbox" }).click();

  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: words });
  await expect(waiting.getByText("Fact", { exact: true })).toBeVisible();
  await expect(waiting.getByText(`Remember: ${words}`)).toBeVisible();
  await expect(waiting.getByTestId("proposal-detail")).toContainText("qbot would keep this as fact 1 of your Facts");
  // Nothing is kept before the Owner says so.
  await page.goto("/settings/facts");
  await expect(page.getByText("No facts yet.")).toBeVisible();

  await page.goto("/inbox");
  await waiting.getByRole("button", { name: "Remember" }).click();
  const decided = page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: words });
  await expect(decided.getByRole("status")).toHaveText(/^Approved /);

  // The link opens the Task's Conversation in the chat.
  await decided.getByRole("link", { name: question }).click();
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(task.getByTestId("task-answer")).toHaveText("Approved: Remembered as fact 1.");
  await expect(task.getByRole("list", { name: "What qbot did" })).toHaveText(`Remembered fact 1: ${words}`);
  await page.goto("/settings/facts");
  await expect(facts(page)).toHaveText([new RegExp(words.replace(/[()]/g, "\\$&"))]);
});
