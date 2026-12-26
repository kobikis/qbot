import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

// Schedules run on the server's real clock (the e2e app's timer ticks each second), so these
// tests make and manage them on the page; when runs start, missed runs and skip checks are tested
// on the fake clock in tests/test_schedules.py. Other tests share the server: find schedules by text.

function scheduleRow(page: Page, text: string) {
  return page.getByRole("list", { name: "Schedules" }).getByRole("listitem").filter({ hasText: text });
}

/** The next whole minute at least 15 s away, in this machine's time zone (the server's too). */
function nextMinute(): { date: string; time: string } {
  const at = new Date(Date.now() + 15_000);
  at.setSeconds(0, 0);
  at.setMinutes(at.getMinutes() + 1);
  const two = (value: number) => String(value).padStart(2, "0");
  return { date: `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`, time: `${two(at.getHours())}:${two(at.getMinutes())}` };
}

async function deleteSchedule(page: Page, text: string) {
  const row = scheduleRow(page, text);
  await row.getByRole("button", { name: /^Delete schedule/ }).click();
  await row.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(row).toHaveCount(0);
}

test("the Owner schedules a Task on the Schedules page, and pauses, resumes and deletes it", async ({ page }) => {
  const text = `Summarise my unread mail ${randomUUID()}`;
  await page.goto("/schedules");
  const form = page.getByRole("form", { name: "New schedule" });

  await form.getByLabel("Task").fill(text);
  await form.getByLabel("Repeat").selectOption("weekly");
  await form.getByRole("group", { name: "Days" }).getByRole("checkbox", { name: "Fri" }).check();
  await form.getByLabel("Time").fill("07:30");
  await form.getByLabel("Only if there's unread mail from").fill("dana@example.com");
  await form.getByLabel("Answers on").selectOption("web");
  await form.getByLabel("Model").selectOption({ label: "Sonnet 5.6" });
  await form.getByRole("button", { name: "Add schedule" }).click();

  const row = scheduleRow(page, text);
  await expect(row).toContainText("every Monday and Friday at 07:30");
  await expect(row.getByTestId("schedule-answers")).toHaveText("· answers on the web only");
  await expect(row.getByTestId("schedule-model")).toHaveText("· runs on Sonnet 5.6");
  await expect(row).toContainText("only if there's unread mail from dana@example.com");
  await expect(row.getByTestId("schedule-runs")).toHaveText(/^Next run \w{3} \d{1,2} \w{3}, 07:30 · Hasn't run yet$/);
  await expect(form.getByLabel("Task")).toHaveValue("");

  await row.getByRole("button", { name: /^Pause schedule/ }).click();
  await expect(row.getByTestId("schedule-runs")).toHaveText(/^Paused · /);
  await row.getByRole("button", { name: /^Resume schedule/ }).click();
  await expect(row.getByTestId("schedule-runs")).toHaveText(/^Next run /);

  await deleteSchedule(page, text);
});

test("the Schedules form says what's wrong with a schedule qbot refuses", async ({ page }) => {
  await page.goto("/schedules");
  const form = page.getByRole("form", { name: "New schedule" });

  await form.getByLabel("Task").fill(`Too late ${randomUUID()}`);
  await form.getByLabel("Repeat").selectOption("once");
  await form.getByLabel("Date", { exact: true }).fill("2020-01-01");
  await form.getByRole("button", { name: "Add schedule" }).click();

  await expect(form.getByRole("alert")).toHaveText("That time has already passed.");
});

test("a schedule typed in the chat waits for the Owner's approval, and never reaches the model", async ({ page }) => {
  const text = `remind me what's on my calendar ${randomUUID()}`;
  await page.goto("/chat");

  await page.getByRole("textbox", { name: "Ask qbot" }).fill(`schedule every day at 9 ${text}`);
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  await expect(page).toHaveURL(/\/inbox$/);
  await expect(page.getByText(/^Schedule #\d+ waits for your approval in the Inbox: every day at 09:00/)).toBeVisible();
  const proposal = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: text });
  await expect(proposal.getByTestId("proposal-detail")).toContainText("Runs: every day at 09:00");
  await proposal.getByRole("link", { name: /^See schedule #\d+ on the Schedules page$/ }).click();

  await expect(page).toHaveURL(/\/schedules$/);
  const row = scheduleRow(page, text);
  await expect(row).toContainText("Waiting for approval");
  await expect(row.getByTestId("schedule-runs")).toHaveText("Waits for your approval · Hasn't run yet");
  await expect(row.getByRole("button", { name: /^Pause schedule/ })).toHaveCount(0);

  await row.getByRole("link", { name: "Approve in the Inbox" }).click();
  await proposal.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: text })).toContainText("Approved");

  await page.goto("/schedules");
  await expect(row.getByTestId("schedule-runs")).toHaveText(/^Next run \w{3} \d{1,2} \w{3}, 09:00/);

  await page.goto("/chat");
  await expect(page.getByRole("listitem", { name: `schedule every day at 9 ${text}` })).toHaveCount(0);
  await page.goto("/schedules");
  await deleteSchedule(page, text);
});

async function addSchedule(page: Page, text: string, when: { date: string; time: string }, repeat: "once" | "daily") {
  const form = page.getByRole("form", { name: "New schedule" });
  await form.getByLabel("Task").fill(text);
  await form.getByLabel("Repeat").selectOption(repeat);
  if (repeat === "once") await form.getByLabel("Date", { exact: true }).fill(when.date);
  await form.getByLabel("Time").fill(when.time);
  await form.getByRole("button", { name: "Add schedule" }).click();
  await expect(scheduleRow(page, text)).toHaveCount(1);
}

test("schedules run within their minute, track a value under the answer, and Edit keeps the number and values", async ({ page }) => {
  // It waits for real runs on the server's clock.
  test.setTimeout(150_000);
  const id = randomUUID().slice(0, 8);
  const once = `track: TLV–BKK June ${id} = 612 $`;
  const daily = `track: BKK hotel ${id} = 80 USD`;
  const edited = `Check the hotel again ${id}`;
  const when = nextMinute();
  await page.goto("/schedules");
  await addSchedule(page, once, when, "once");
  await addSchedule(page, daily, when, "daily");

  // The one-off runs within its minute, and is finished.
  const oneOff = scheduleRow(page, once);
  await expect(oneOff).toContainText(`once, on ${when.date} at ${when.time}`);
  await expect(oneOff.getByTestId("tracked-series")).toContainText(`TLV–BKK June ${id}$612`, { timeout: 120_000 });
  await expect(oneOff.getByTestId("schedule-runs")).toHaveText(/^Finished: it was a one-off · Ran \w{3} \d{1,2} \w{3}, \d\d:\d\d: Looked the values up\.$/);
  await expect(oneOff.getByRole("button", { name: /^Edit schedule/ })).toHaveCount(0);
  await oneOff.getByText("1 value", { exact: true }).click();
  await expect(oneOff.getByRole("table", { name: `TLV–BKK June ${id}` })).toContainText("$612");

  // Under the run's answer in the chat, qbot's own line. Each run is a Conversation of its own.
  await page.goto("/chat");
  await page.getByText(/^Past conversations \(\d+\)$/).click();
  await page.getByRole("list", { name: "Past conversations" }).getByText(once, { exact: true }).click();
  const task = page.getByRole("listitem", { name: once });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in \d+s$/);
  await expect(task.getByRole("list", { name: "What qbot did" })).toHaveText(`Tracked: TLV–BKK June ${id} $612 (first value)`);

  // The daily one ran too; Edit keeps its number and its tracked value.
  await page.goto("/schedules");
  const row = scheduleRow(page, daily);
  await expect(row.getByTestId("tracked-series")).toContainText(`BKK hotel ${id}80 USD`, { timeout: 30_000 });
  const number = (await row.getByTestId("schedule-number").textContent())!;
  await row.getByRole("button", { name: /^Edit schedule/ }).click();
  const editForm = page.getByRole("form", { name: `Edit schedule ${number}`, exact: true });
  await expect(editForm.getByLabel("Task")).toHaveValue(daily);
  await expect(editForm.getByLabel("Repeat")).toHaveValue("daily");

  // What qbot refuses shows in the form, and the schedule stays as it was.
  await editForm.getByLabel("Repeat").selectOption("once");
  await editForm.getByLabel("Date", { exact: true }).fill("2020-01-01");
  await editForm.getByRole("button", { name: "Save" }).click();
  await expect(editForm.getByRole("alert")).toHaveText("That time has already passed.");

  await editForm.getByLabel("Task").fill(edited);
  await editForm.getByLabel("Repeat").selectOption("daily");
  await editForm.getByLabel("Time").fill("06:45");
  await editForm.getByRole("button", { name: "Save" }).click();

  await expect(editForm).toHaveCount(0);
  const after = scheduleRow(page, edited);
  await expect(after.getByTestId("schedule-number")).toHaveText(number);
  await expect(after).toContainText("every day at 06:45");
  await expect(after.getByTestId("tracked-series")).toContainText("80 USD");

  // The Owner deletes a tracked value, then both schedules.
  await after.getByRole("button", { name: `Delete the tracked value BKK hotel ${id}…` }).click();
  await after.getByRole("group", { name: `Delete the tracked value BKK hotel ${id}?` }).getByRole("button", { name: "Delete", exact: true }).click();
  await expect(after.getByTestId("tracked-series")).toHaveCount(0);
  await deleteSchedule(page, edited);
  await deleteSchedule(page, once);
});
