import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

// Watches (qbot#19): typed in the chat, approved in the Inbox, and listed on the Watches page to
// pause, resume and delete. The checks themselves (first check, once-only, limits, the agent
// down) are tested against fake Gmail and GitHub in tests/test_watches.py; here the server's timer
// (each second) checks a watch as soon as it is approved, and with no Gmail connection its last
// error says so. Other tests share the server: find watches by their name.

function watchRow(page: Page, name: string) {
  return page.getByRole("list", { name: "Watches" }).getByRole("listitem").filter({ hasText: name });
}

async function askInChat(page: Page, words: string) {
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(words);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
}

async function deleteWatch(page: Page, name: string) {
  const row = watchRow(page, name);
  await row.getByRole("button", { name: /^Delete watch/ }).click();
  await row.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(row).toHaveCount(0);
}

test("a watch typed in the chat waits for approval in the Inbox, then is checked, paused, resumed and deleted", async ({ page }) => {
  const name = `Invoices ${randomUUID().slice(0, 8)}`;
  await askInChat(page, `watch "${name}" mail from:dana@example.com subject:invoice then summarise it and tell me the amount`);

  await expect(page).toHaveURL(/\/inbox$/);
  await expect(page.getByText(new RegExp(`^Watch #\\d+ waits for your approval in the Inbox: ${name}\\.$`))).toBeVisible();
  const proposal = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: name });
  await expect(proposal).toContainText("Watch");
  await expect(proposal.getByTestId("proposal-detail")).toContainText("Looks at Gmail: from:dana@example.com subject:invoice");
  await expect(proposal.getByTestId("proposal-detail")).toContainText("Then: ask qbot: summarise it and tell me the amount");
  await proposal.getByRole("link", { name: /^See watch #\d+ on the Watches page$/ }).click();

  await expect(page).toHaveURL(/\/watches$/);
  const row = watchRow(page, name);
  await expect(row.getByTestId("watch-status")).toHaveText("· Waits for your approval in the Inbox");
  await expect(row).toContainText("Gmail: from:dana@example.com subject:invoice");
  await expect(row).toContainText("Then: ask qbot: summarise it and tell me the amount");
  await expect(row.getByRole("button", { name: /^Pause watch/ })).toHaveCount(0);
  await row.getByRole("link", { name: "Approve in the Inbox" }).click();

  await expect(page).toHaveURL(/\/inbox$/);
  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: name });
  await waiting.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: name })).toContainText("Approved");

  await page.goto("/watches");
  await expect(row.getByTestId("watch-status")).toContainText("Active");
  await expect(row.getByTestId("watch-last-error")).toContainText("Gmail isn't connected", { timeout: 15_000 });
  await row.getByRole("button", { name: /^Pause watch/ }).click();
  await expect(row.getByTestId("watch-status")).toHaveText("· Paused");
  await expect(row.getByTestId("watch-last-error")).toContainText("Gmail isn't connected");
  await row.getByRole("button", { name: /^Resume watch/ }).click();
  await expect(row.getByTestId("watch-status")).toContainText("Active");

  await deleteWatch(page, name);
});

test("deleting a watch that waits for approval takes it out of the Inbox", async ({ page }) => {
  const name = `Reviews ${randomUUID().slice(0, 8)}`;
  await askInChat(page, `watch "${name}" github review_requested octo-org/widgets then tell me`);
  await expect(page).toHaveURL(/\/inbox$/);
  await expect(page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: name })).toHaveCount(1);

  await page.goto("/watches");
  await expect(watchRow(page, name)).toContainText("GitHub: review_requested on octo-org/widgets");
  await deleteWatch(page, name);

  await page.goto("/inbox");
  await expect(page.getByText(/^(Nothing waiting|\d+ waiting)$/)).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: name })).toHaveCount(0);
});

test("the chat says what's wrong with a watch it can't read", async ({ page }) => {
  await askInChat(page, `watch the weather ${randomUUID()} then tell me`);
  const alert = page.getByRole("alert").filter({ hasText: "A watch looks at mail, github or calendar." });
  await expect(alert).toContainText("Say it like");
});
