import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

// Lists (qbot#10, ported from software-factory #273): Notes with items. `list …` in the chat is
// answered by qbot itself, with no model; the e2e app's fake model answers "add to lists: …" and
// "change list value: …" with qbot's List tools (tests/support/list_scripts.py). The server is
// shared with other specs: each test names its Lists with a word of its own.

const word = () => randomUUID().slice(0, 8);

async function say(page: Page, text: string) {
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(text);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
}

const toast = (page: Page, text: string) => page.getByText(text, { exact: true });

test("`list …` in the web chat makes a List and a key–value List, with no Task, and `list delete` asks Delete or Keep", async ({ page }) => {
  const run = word();
  const groceries = `groceries ${run}`;
  await page.goto("/chat");

  await say(page, `list ${groceries}: milk, eggs, bread`);
  await expect(toast(page, `${groceries}: added 3 (3 open)`)).toBeVisible();
  await expect(page).toHaveURL(/\/notes$/);
  const list = page.getByRole("article", { name: groceries });
  await expect(list.getByRole("list", { name: "Items", exact: true }).getByRole("checkbox")).toHaveCount(3);

  await page.goto("/chat");
  await say(page, `list phones-${run}: kobi: 0546566578, bub: 1234`);
  await expect(toast(page, `phones-${run}: added kobi, bub`)).toBeVisible();
  await page.goto("/chat");
  await say(page, `list phones-${run}: bub: 0521112233`);
  await expect(toast(page, `phones-${run}: bub changed from 1234 to 0521112233`)).toBeVisible();
  await expect(page.getByRole("article", { name: `phones-${run}` }).getByLabel("Value of bub")).toHaveValue("0521112233");

  await page.goto("/chat");
  await say(page, `list delete ${groceries}`);
  await expect(toast(page, `Delete ${groceries} and its 3 items?`)).toBeVisible();
  const question = page.getByRole("group", { name: `Delete “${groceries}”?` });
  await question.getByRole("button", { name: "Keep" }).click();
  await expect(toast(page, `Kept ${groceries}.`)).toBeVisible();
  await expect(list).toBeVisible();

  await page.goto("/chat");
  await say(page, `list delete phones-${run}`);
  await page.getByRole("group", { name: `Delete “phones-${run}”?` }).getByRole("button", { name: "Delete" }).click();
  await expect(toast(page, `Deleted phones-${run}.`)).toBeVisible();
  await expect(page.getByRole("article", { name: `phones-${run}` })).toHaveCount(0);

  // None of it reached the model: no Conversation was started.
  const past = (await (await page.request.get("/api/conversations")).json()) as { conversations: { title: string }[] };
  expect(past.conversations.filter((c) => c.title.includes(run))).toEqual([]);
});

test("the Owner makes a List on the Notes page, adds items and an entry, ticks one, edits a value, clears done and finds it by a key", async ({ page }) => {
  const run = word();
  const name = `packing ${run}`;
  await page.goto("/notes");
  await page.getByRole("button", { name: "New list" }).click();
  const form = page.getByRole("form", { name: "New list" });
  await form.getByLabel("Name").fill(name);
  await form.getByRole("button", { name: "Create list" }).click();

  const list = page.getByRole("article", { name });
  await expect(list.getByRole("heading", { name })).toBeFocused();
  await list.getByLabel("Add item").fill("passport, charger, hotel: 03-555 1234");
  await list.getByRole("button", { name: "Add", exact: true }).click();
  const items = list.getByRole("list", { name: "Items", exact: true });
  await expect(items.getByRole("checkbox")).toHaveCount(2);
  await expect(list.getByLabel("Value of hotel")).toHaveValue("03-555 1234");

  await list.getByRole("button", { name: "Move charger up" }).click();
  await expect(items.getByRole("listitem")).toHaveText(["charger", "passport"]);

  // The tick is saved, then the item moves under Done: a click, not check(), which wants the box ticked at once.
  await items.getByRole("checkbox", { name: "passport" }).click();
  const done = list.getByRole("list", { name: "Done items" });
  await expect(done.getByRole("checkbox", { name: "passport" })).toBeChecked();
  await expect(list.getByRole("heading", { name: "Done (1)" })).toBeVisible();

  await list.getByLabel("Value of hotel").fill("03-555 9999");
  await list.getByLabel("Value of hotel").press("Enter");
  await expect(list.getByLabel("Value of hotel")).toHaveValue("03-555 9999");

  await page.reload();
  await page.getByRole("searchbox", { name: "Search Notes" }).fill(`hotel ${run}`);
  const found = page.getByRole("list", { name: "Notes" }).getByRole("listitem").filter({ hasText: name });
  await expect(found).toContainText("List · 1 open, 1 entry");
  await found.getByRole("button").click();
  const again = page.getByRole("article", { name });
  await expect(again.getByRole("list", { name: "Done items" }).getByRole("checkbox", { name: "passport" })).toBeChecked();
  await expect(again.getByLabel("Value of hotel")).toHaveValue("03-555 9999");

  await again.getByRole("button", { name: "Clear done" }).click();
  await expect(again.getByRole("heading", { name: /^Done/ })).toHaveCount(0);
  await expect(again.getByText("List · 1 open, 1 entry")).toBeVisible();

  await again.getByRole("button", { name: `Delete “${name}”…` }).click();
  await page.getByRole("group", { name: `Delete “${name}”?` }).getByRole("button", { name: "Delete" }).click();
  await expect(page.getByRole("article", { name })).toHaveCount(0);
});

test("qbot adds items to Lists, says so under its answer, and a changed value waits for the Owner in the Inbox", async ({ page }) => {
  const run = word();
  const phones = `phones-${run}`;
  await page.goto("/chat");
  await say(page, `list ${phones}: bub: 1234`);
  await expect(toast(page, `${phones}: added bub`)).toBeVisible();

  await page.goto("/chat");
  const request = `add to lists: packing ${run}: passport, charger | ${phones}: dana: 054-999 88 77`;
  await say(page, request);
  const task = page.getByRole("listitem", { name: request });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(task.getByTestId("task-answer")).toHaveText("I've put those on your lists.");
  await expect(task.getByRole("list", { name: "What qbot did" }).getByRole("listitem")).toHaveText([`Added 2 items to packing ${run}.`, `Added 1 item to ${phones}.`]);

  const change = `change list value: ${phones} | bub | 0521112233`;
  await say(page, change);
  const changing = page.getByRole("listitem", { name: change });
  await expect(changing.getByTestId("task-status")).toHaveText("Waiting for your approval in the Inbox", { timeout: 15_000 });
  await changing.getByRole("link", { name: "Open the Inbox" }).click();

  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: phones });
  await expect(waiting.getByText("List value", { exact: true })).toBeVisible();
  await expect(waiting.getByText(`Change bub from 1234 to 0521112233 in ${phones}?`)).toBeVisible();
  await waiting.getByRole("button", { name: "Approve" }).click();
  const approved = page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: phones });
  await expect(approved.getByRole("status")).toHaveText(/^Approved /);

  await approved.getByRole("link", { name: change }).click();
  const decided = page.getByRole("listitem", { name: change });
  await expect(decided.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(decided.getByRole("list", { name: "What qbot did" })).toHaveText(`Changed bub from 1234 to 0521112233 in ${phones}.`);

  await page.goto("/notes");
  await page.getByRole("list", { name: "Notes" }).getByRole("button").filter({ hasText: phones }).click();
  const list = page.getByRole("article", { name: phones });
  await expect(list.getByLabel("Value of bub")).toHaveValue("0521112233");
  await expect(list.getByLabel("Value of dana")).toHaveValue("054-999 88 77");
});
