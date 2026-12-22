import { expect, test, type Page } from "@playwright/test";

// The Browser (qbot#57, ADR-0007): off until the Owner turns it on in Settings → Browser; then a
// Task reads a page in it. The e2e app's Browser is a fake serving fixture pages
// (tests/support/fake_browser.py), and "browse: <url> | <step>…" makes the fake model open the
// page, take each step, and answer with what the Browser showed (tests/support/browser_model.py).
// The switch is the whole app's, so these run in turn.
test.describe.configure({ mode: "serial" });

async function ask(page: Page, text: string) {
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(text);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: text }).last();
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in \d+s$/, { timeout: 15_000 });
  return task.getByTestId("task-answer");
}

async function browserSwitch(page: Page) {
  await page.goto("/settings/browser");
  await expect(page.getByRole("heading", { name: "Browser" })).toBeVisible();
  const toggle = page.getByRole("switch", { name: "Use the Browser" });
  await expect(toggle).toBeEnabled();
  return toggle;
}

test("the Browser is off until the Owner turns it on, then a Task reads a page in it", async ({ page }) => {
  const toggle = await browserSwitch(page);
  await expect(toggle).toHaveAttribute("aria-checked", "false");

  const refused = await ask(page, "browse: https://stays.example/");
  await expect(refused).toContainText("The Browser is off.");
  await expect(refused).toContainText("Settings → Browser");

  await (await browserSwitch(page)).click();
  await expect(page.getByRole("switch", { name: "Use the Browser" })).toHaveAttribute("aria-checked", "true");

  const answer = await ask(page, "browse: https://stays.example/ | read");
  await expect(answer).toContainText("From the Browser:");
  await expect(answer).toContainText("Title: Stays by the Sea: find a hotel");
  await expect(answer).toContainText('[3] searchbox "Where"');
  await expect(answer).toContainText("the page's own text");
});

test("the Browser fills in a hotel search and answers with a link that carries it (qbot#60)", async ({ page }) => {
  const toggle = await browserSwitch(page);
  if ((await toggle.getAttribute("aria-checked")) !== "true") await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "true");

  const answer = await ask(page, "browse: https://stays.example/ | fill 3 Haifa | fill 4 2027-01-10 | fill 5 2027-01-12 | select 6 3 | click 7");
  await expect(answer).toContainText("From 2027-01-10 to 2027-01-12, 3 guests.");
  await expect(answer).toContainText("https://stays.example/stay/port-inn?checkin=2027-01-10&checkout=2027-01-12&guests=3");
});
