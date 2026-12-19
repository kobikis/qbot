import { expect, test } from "@playwright/test";

// Settings → Connections against the fake MCP server with OAuth (tests/e2e_app.py): every address
// reaches it, and its consent page sends the browser straight back. "MCP call: <connection> <title>"
// makes the fake model call that connection's create_task, an Ask call.
test("adding an MCP server with OAuth, then approving an Ask call in the Inbox", async ({ page }) => {
  const name = `tasks${test.info().workerIndex}${Date.now() % 100_000}`;
  await page.goto("/settings/connections");
  const form = page.getByRole("form", { name: "Add MCP server" });
  await form.getByLabel("Name").fill(name);
  await form.getByLabel("Address").fill("https://tasks.mcp.example/mcp");
  await expect(form.getByRole("radio", { name: "OAuth" })).toHaveAttribute("aria-checked", "true");
  await form.getByRole("button", { name: "Add" }).click();

  const card = page.getByRole("listitem", { name });
  await expect(card.getByTestId("connection-status")).toHaveText("Not connected");
  await card.getByRole("button", { name: "Connect" }).click();

  // The fake consents at once and sends the browser back to Settings.
  await expect(page.getByText(`Signed in to ${name}. qbot lists its tools now.`)).toBeVisible();
  await expect(page).toHaveURL(/\/settings\/connections$/);
  await expect(card.getByTestId("connection-status")).toHaveText("Connected");
  const tools = card.getByRole("list", { name: `Tools of ${name}` });
  const create = tools.getByRole("listitem", { name: "create_task" });
  await expect(create.getByText("Action", { exact: true })).toBeVisible();
  await expect(create.getByRole("radio", { name: "Ask" })).toHaveAttribute("aria-checked", "true");
  await expect(tools.getByRole("listitem", { name: "search_tasks" }).getByText("Read", { exact: true })).toBeVisible();

  // Switching an action On warns first; it stays at Ask unless the Owner goes on.
  await create.getByRole("radio", { name: "On" }).click();
  const warning = create.getByRole("alertdialog", { name: "Switch create_task On?" });
  await expect(warning).toContainText("create_task is an action: it can send, change or delete things");
  await warning.getByRole("button", { name: "Keep at Ask" }).click();
  await expect(create.getByRole("radio", { name: "Ask" })).toHaveAttribute("aria-checked", "true");

  const question = `MCP call: ${name} Pay rent`;
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText("Waiting for your approval in the Inbox", { timeout: 15_000 });
  await task.getByRole("link", { name: "Open the Inbox" }).click();

  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: question });
  await expect(waiting.getByText("MCP call", { exact: true })).toBeVisible();
  await expect(waiting.getByText(`Call create_task on ${name}`)).toBeVisible();
  await expect(waiting.getByTestId("proposal-detail")).toContainText('"title": "Pay rent"');
  await waiting.getByRole("button", { name: "Approve" }).click();

  const decided = page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: question });
  await expect(decided.getByRole("status")).toHaveText(/^Approved /);
  await decided.getByRole("link", { name: question }).click();
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in /, { timeout: 15_000 });
  await expect(task.getByTestId("task-answer")).toContainText(`${name} answered create_task`);
  await expect(task.getByTestId("task-answer")).toContainText('create_task got {"title": "Pay rent"}');
});
