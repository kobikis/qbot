import { expect, test } from "@playwright/test";

const PLACES = ["Chat", "Notes", "To-dos", "Schedules", "Watches", "Inbox", "Skills", "Settings"];

test("every place is in the sidebar and opens its page", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveTitle("qbot");
  const nav = page.getByRole("navigation", { name: "Main" });

  for (const place of PLACES) {
    await nav.getByRole("link", { name: place }).click();
    await expect(page.getByRole("heading", { level: 1, name: place })).toBeVisible();
    await expect(nav.getByRole("link", { name: place })).toHaveAttribute("aria-current", "page");
  }
});

test("the tab shows qbot's icon, served without a session", async ({ page, request }) => {
  await page.goto("/");
  await expect(page.locator('link[rel="icon"]')).toHaveAttribute("href", "/favicon.svg");

  const icon = await request.get("/favicon.svg", { headers: { cookie: "" } });
  expect(icon.status()).toBe(200);
  expect(icon.headers()["content-type"]).toContain("image/svg+xml");
  expect(await icon.text()).toContain("<svg");
});

test("a page path loads on its own, and 127.0.0.1 moves to localhost", async ({ page }) => {
  await page.goto("/todos");
  await expect(page.getByRole("heading", { level: 1, name: "To-dos" })).toBeVisible();
  await expect(page.getByRole("form", { name: "New to-do" })).toBeVisible();

  const port = new URL(page.url()).port;
  await page.goto(`http://127.0.0.1:${port}/inbox`);
  await expect(page).toHaveURL(`http://localhost:${port}/inbox`);
  await expect(page.getByRole("heading", { level: 1, name: "Inbox" })).toBeVisible();
});

test("a pasted secret is saved, never shown again, replaced and deleted", async ({ page }) => {
  const value = "sk-ant-e2e-not-a-real-key";
  await page.goto("/settings");
  await expect(page).toHaveURL(/\/settings\/secrets$/);
  await expect(page.getByText("No secrets yet.")).toBeVisible();

  await page.getByLabel("Name").fill("anthropic-api-key");
  await page.getByLabel("Value").fill(value);
  await page.getByRole("button", { name: "Save", exact: true }).click();

  await expect(page.getByText("Secret saved")).toBeVisible();
  const row = page.getByRole("listitem", { name: "anthropic-api-key" });
  await expect(row).toContainText("Saved");
  await expect(page.getByLabel("Value")).toHaveValue("");
  expect(await page.content()).not.toContain(value);

  await row.getByRole("button", { name: "Replace" }).click();
  await row.getByLabel("New value for anthropic-api-key").fill("sk-ant-second");
  await row.getByRole("button", { name: "Save" }).click();
  await expect(row.getByRole("button", { name: "Replace" })).toBeVisible();

  await row.getByRole("button", { name: "Delete" }).click();
  await row.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("Secret deleted")).toBeVisible();
  await expect(page.getByText("No secrets yet.")).toBeVisible();
});

test("the theme can be set to light or dark, and back to the system's", async ({ page }) => {
  await page.goto("/settings/appearance");
  const html = page.locator("html");

  await page.getByRole("radio", { name: "Light" }).click();
  await expect(html).toHaveAttribute("data-theme", "light");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "light");

  await page.getByRole("radio", { name: "Dark" }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await page.getByRole("radio", { name: "System" }).click();
  await expect(html).not.toHaveAttribute("data-theme", /.*/);
});
