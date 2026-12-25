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
  await card.getByRole("button", { name: "Connect", exact: true }).click();

  // The fake consents at once and sends the browser back to Settings.
  await expect(page.getByText(`Signed in to ${name}. qbot lists its tools now.`)).toBeVisible();
  await expect(page).toHaveURL(/\/settings\/connections$/);
  await expect(card.getByTestId("connection-status")).toHaveText("Connected");
  // Connected, with nothing to review: its card is collapsed to one line, until the Owner opens it.
  await expect(card.getByTestId("tool-count")).toHaveText("2 tools: 0 On · 2 Ask · 0 Off");
  await card.getByRole("button", { name, expanded: false }).click();
  const tools = card.getByRole("list", { name: `Tools of ${name}` });
  const create = tools.getByRole("listitem", { name: "create_task" });
  await expect(create.getByText("Action", { exact: true })).toBeVisible();
  await expect(create.getByRole("radio", { name: "Ask" })).toHaveAttribute("aria-checked", "true");
  await expect(tools.getByRole("listitem", { name: "search_tasks" }).getByText("Read", { exact: true })).toBeVisible();

  // Its answers count as reading the Owner's data until they say it is public data (qbot#82).
  const isPublic = card.getByRole("switch", { name: "Its answers are public data" });
  await expect(isPublic).toHaveAttribute("aria-checked", "false");
  await isPublic.click();
  await expect(isPublic).toHaveAttribute("aria-checked", "true");
  await expect(card.getByText("never closes your web search or the Browser")).toBeVisible();
  await isPublic.click();
  await expect(isPublic).toHaveAttribute("aria-checked", "false");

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

// Long lists fold (qbot#40): each card to one line, its tool list on its own; the browser remembers.
test("a connection's card and its tools collapse and expand, stay so after a reload, and open anyway when it needs the Owner", async ({ page, context }) => {
  const name = `fold${test.info().workerIndex}${Date.now() % 100_000}`;
  await page.goto("/settings/connections");
  const form = page.getByRole("form", { name: "Add MCP server" });
  await form.getByLabel("Name").fill(name);
  await form.getByLabel("Address").fill("https://fold.mcp.example/mcp");
  await form.getByRole("button", { name: "Add" }).click();

  // Not connected: it needs the Owner, so it shows open.
  const card = page.getByRole("listitem", { name });
  const header = card.getByRole("button", { name: new RegExp(`^${name} `) });
  await expect(header).toHaveAttribute("aria-expanded", "true");
  await expect(header).toContainText("Not connected");
  await expect(header).toContainText("No tools");
  await card.getByRole("button", { name: "Connect", exact: true }).click();
  await expect(page.getByText(`Signed in to ${name}. qbot lists its tools now.`)).toBeVisible();

  // Connected, nothing to review: one line, with its tools counted by switch.
  await expect(header).toHaveAttribute("aria-expanded", "false");
  await expect(header).toHaveAccessibleName(`${name} Connected 2 tools: 0 On · 2 Ask · 0 Off`);
  const tools = card.getByRole("list", { name: `Tools of ${name}` });
  await expect(tools).toBeHidden();
  await expect(card.getByRole("button", { name: "Check" })).toBeHidden();

  // By keyboard: the header opens the card; then its tool list folds on its own.
  await header.focus();
  await page.keyboard.press("Enter");
  await expect(header).toHaveAttribute("aria-expanded", "true");
  await expect(tools).toBeVisible();
  const toolsHeader = card.getByRole("button", { name: "Tools", exact: true });
  await toolsHeader.click();
  await expect(toolsHeader).toHaveAttribute("aria-expanded", "false");
  await expect(tools).toBeHidden();
  await expect(card.getByRole("button", { name: "Check" })).toBeVisible();

  await page.reload();
  await expect(header).toHaveAttribute("aria-expanded", "true");
  await expect(toolsHeader).toHaveAttribute("aria-expanded", "false");
  await expect(tools).toBeHidden();

  // Collapse all and Expand all, remembered too; Expand all opens the tool lists as well.
  await page.getByRole("button", { name: "Collapse all" }).click();
  await expect(header).toHaveAttribute("aria-expanded", "false");
  await page.reload();
  await expect(header).toHaveAttribute("aria-expanded", "false");
  await page.getByRole("button", { name: "Expand all" }).click();
  await expect(header).toHaveAttribute("aria-expanded", "true");
  await expect(tools).toBeVisible();

  // Closed in another tab while all was well; then it needs the Owner again (removed and added
  // back, not connected): it opens anyway.
  const other = await context.newPage();
  await other.goto("/settings/connections");
  const otherHeader = other.getByRole("listitem", { name }).getByRole("button", { name: new RegExp(`^${name} `) });
  await otherHeader.click();
  await expect(otherHeader).toHaveAttribute("aria-expanded", "false");
  await other.close();

  await card.getByRole("button", { name: "Remove", exact: true }).click();
  await card.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(card).toHaveCount(0);
  await form.getByLabel("Name").fill(name);
  await form.getByLabel("Address").fill("https://fold.mcp.example/mcp");
  await form.getByRole("button", { name: "Add" }).click();
  await page.reload();
  await expect(card.getByTestId("connection-status")).toHaveText("Not connected");
  await expect(header).toHaveAttribute("aria-expanded", "true");
});

// A server with scopes that only read (qbot#98): the Owner chooses, sees what was granted, and is
// asked to sign in again to turn on a tool that needs more.
test("signing in read-only, then giving more access to turn on an action", async ({ page }) => {
  const name = `scoped${test.info().workerIndex}${Date.now() % 100_000}`;
  await page.goto("/settings/connections");
  const form = page.getByRole("form", { name: "Add MCP server" });
  await form.getByLabel("Name").fill(name);
  await form.getByLabel("Address").fill("https://scoped.mcp.example/mcp");
  await form.getByRole("button", { name: "Add" }).click();

  const card = page.getByRole("listitem", { name });
  await card.getByRole("button", { name: "Connect", exact: true }).click();
  const choice = card.getByRole("group", { name: `What may qbot do on ${name}?` });
  await expect(choice.getByRole("radio", { name: "Read only" })).toHaveAttribute("aria-checked", "true");
  await choice.getByText("The 2 scopes qbot asks for").click();
  await expect(choice.getByRole("listitem")).toHaveText(["tasks:read", "offline_access"]);
  await choice.getByRole("button", { name: "Continue to sign in" }).click();

  await expect(page.getByText(`Signed in to ${name}. qbot lists its tools now.`)).toBeVisible();
  await expect(card.getByTestId("tool-count")).toHaveText("2 tools: 0 On · 1 Ask · 1 Off");
  await card.getByRole("button", { name, expanded: false }).click();
  await card.getByText("Access: read-only · 2 scopes granted").click();
  await expect(card.getByRole("list", { name: `Scopes granted to ${name}` }).getByRole("listitem")).toHaveText(["tasks:read", "offline_access"]);

  const create = card.getByRole("list", { name: `Tools of ${name}` }).getByRole("listitem", { name: "create_task" });
  await expect(create.getByRole("radio", { name: "Off" })).toHaveAttribute("aria-checked", "true");
  await create.getByRole("radio", { name: "Ask" }).click();
  await expect(choice.getByText("create_task needs more than read-only access.")).toBeVisible();
  await expect(choice.getByRole("radio", { name: "Full access" })).toHaveAttribute("aria-checked", "true");
  await choice.getByRole("button", { name: "Continue to sign in" }).click();

  await expect(card.getByText("Access: full · 3 scopes granted")).toBeVisible();
  await expect(create.getByRole("radio", { name: "Ask" })).toHaveAttribute("aria-checked", "true");
});
