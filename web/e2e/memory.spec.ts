import { expect, test, type Page } from "@playwright/test";

// Memory (qbot#12): qbot remembers each Task it answered, recalls it in later Tasks, and the Owner
// reviews, forgets and pauses it in Settings → Memory. Other specs' Tasks are remembered too, so
// these tests search for their own words; pausing affects the whole app, so they run in turn.
// The fake model answers "recall memory: <words>" with what `recall` found
// (tests/support/memory_model.py).
test.describe.configure({ mode: "serial" });

const unique = (stem: string) => `${stem}${test.info().workerIndex}x${Date.now()}`;

async function ask(page: Page, text: string) {
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(text);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: text });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in \d+s$/, { timeout: 15_000 });
  return task.getByTestId("task-answer");
}

function memories(page: Page) {
  return page.getByRole("list", { name: "Memories" }).getByRole("listitem");
}

function summary(page: Page) {
  return page.getByRole("status", { name: "Memory summary" });
}

async function openMemory(page: Page, search: string) {
  await page.goto("/settings/memory");
  await expect(page.getByRole("heading", { name: "Memory" })).toBeVisible();
  await page.getByRole("searchbox", { name: "Search memory" }).fill(search);
}

test("a later Task recalls an earlier one; the Owner finds it in Memory and forgets it", async ({ page }) => {
  const word = unique("parsers");
  const question = `Which TOML ${word} does Python have?`;
  await ask(page, question);

  const recalled = await ask(page, `recall memory: ${word}`);
  await expect(recalled).toContainText("From memory:");
  await expect(recalled).toContainText(`1 earlier Task matches “${word}”`);
  await expect(recalled).toContainText(question);

  await openMemory(page, word);
  await expect(summary(page)).toHaveText(`2 memories match “${word}”.`);
  // Newest first: the recall, then the question it recalled.
  await expect(memories(page).first()).toContainText(`recall memory: ${word}`);
  await expect(memories(page).first()).toContainText("read your private data");
  const row = memories(page).filter({ hasText: question }).filter({ hasNotText: "recall memory" });
  await expect(row).toContainText("From a chat");
  await expect(row).not.toContainText("from external content");

  for (const title of [`recall memory: ${word}`, question]) {
    const entry = page.getByRole("listitem", { name: title, exact: true });
    await entry.getByRole("button", { name: `Forget “${title}”…` }).click();
    await entry.getByRole("group", { name: `Forget “${title}”?` }).getByRole("button", { name: "Forget", exact: true }).click();
    await expect(entry).toHaveCount(0);
  }
  await expect(summary(page)).toHaveText(`Nothing it remembers matches “${word}”.`);

  // Forgotten, it can't be recalled.
  const again = await ask(page, `recall memory: ${word}`);
  await expect(again).toContainText(`No earlier Task matches “${word}”.`);
});

test("paused memory remembers nothing new; Forget everything asks for the word first", async ({ page }) => {
  await page.goto("/settings/memory");
  const pause = page.getByRole("switch", { name: "Pause memory" });
  await expect(pause).toHaveAttribute("aria-checked", "false");
  await pause.click();
  await expect(pause).toHaveAttribute("aria-checked", "true");
  await expect(page.getByText("Paused: qbot answers, but remembers nothing new.")).toBeVisible();

  const word = unique("testing");
  await ask(page, `Testing qbot ${word}`);
  await openMemory(page, word);
  await expect(summary(page)).toHaveText(`Nothing it remembers matches “${word}”. Memory is paused: nothing new is remembered.`);

  await page.getByRole("searchbox", { name: "Search memory" }).fill("");
  await page.getByRole("button", { name: "Forget everything…" }).click();
  const form = page.getByRole("form", { name: "Forget everything" });
  const confirm = form.getByRole("button", { name: "Forget everything", exact: true });
  await expect(confirm).toBeDisabled();
  await form.getByLabel("Type forget to confirm").fill("forge");
  await expect(confirm).toBeDisabled();
  await form.getByLabel("Type forget to confirm").fill("forget");
  await confirm.click();
  // Paused, so nothing else is remembered meanwhile.
  await expect(summary(page)).toHaveText("qbot remembers nothing yet. Memory is paused: nothing new is remembered.");

  await pause.click();
  await expect(pause).toHaveAttribute("aria-checked", "false");
  await expect(page.getByText("qbot remembers each Task it answers.")).toBeVisible();
});
