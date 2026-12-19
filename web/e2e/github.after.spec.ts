import { expect, test, type Page } from "@playwright/test";

// Connecting GitHub in Settings → GitHub (qbot#17), against the e2e app's fake GitHub
// (tests/support/fake_github.py), which knows a token by its shape. The card's check asks it, and
// qbot's GitHub tools read it through the gateway with the token from the (in-memory) Keychain.
// No test reaches GitHub. It runs after the other specs: a connected GitHub lists its token in
// Settings → Secrets, which shell.spec.ts expects empty.

// Built at run time: no token-shaped text sits in the source.
const TOKEN = ["github_pat_", "11PLANTEDe2e", "x9Kq2Lm0Zt"].join("");
const CLASSIC = ["ghp_", "PLANTEDe2eclassic0123456789"].join("");
const REFUSED = ["github_pat_", "11PLANTEDrefused", "x0123"].join("");
const NOTIFY = ["ghp_", "PLANTEDe2enotifications0123"].join("");

test.describe.configure({ mode: "serial" });

async function openGitHub(page: Page) {
  await page.goto("/settings/github");
  await expect(
    page.getByRole("heading", { level: 2, name: "GitHub" }),
  ).toBeVisible();
}

async function paste(page: Page, token: string) {
  await page.getByLabel("Fine-grained token").fill(token);
  await page.getByRole("button", { name: "Check token" }).click();
}

async function ask(page: Page, question: string) {
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in \d+s$/, {
    timeout: 30_000,
  });
  return task.getByTestId("task-answer");
}

test("the card walks the Owner through a fine-grained token with exactly the permissions asked, and explains each refused token", async ({
  page,
}) => {
  await openGitHub(page);
  await expect(page.getByTestId("github-state")).toHaveText("Not connected");
  await expect(
    page.getByRole("link", { name: "Make a token on GitHub" }),
  ).toHaveAttribute(
    "href",
    "https://github.com/settings/personal-access-tokens/new",
  );
  await expect(
    page
      .getByRole("list", { name: "Permissions to set" })
      .getByRole("listitem"),
  ).toHaveText([
    "IssuesRead-only",
    "Pull requestsRead-only",
    "ContentsRead-only",
    "ActionsRead-only",
    "Commit statusesRead-only",
    "MetadataRead-only",
  ]);
  // Read-only until cutover: qbot makes no GitHub writes yet.
  await expect(
    page.getByText(
      "qbot uses this token only for the reads listed above; give it no more than these permissions.",
    ),
  ).toBeVisible();

  for (const [token, words] of [
    [
      REFUSED,
      "GitHub refused this token: it's wrong, expired or revoked. Make a new one and paste it.",
    ],
    [
      CLASSIC,
      "That's a classic token, which reaches every repo you can. Make a fine-grained token instead, for only the repos qbot should read.",
    ],
  ] as const) {
    await paste(page, token);
    await expect(page.getByRole("alert")).toHaveText(words);
    await expect(
      page.getByRole("button", { name: "Connect GitHub" }),
    ).toHaveCount(0);
  }
  await expect(page.getByTestId("github-state")).toHaveText("Not connected");
});

test("the Owner checks a token, sees whose it is and what it reaches, connects, and qbot answers from GitHub", async ({
  page,
}) => {
  await openGitHub(page);
  await paste(page, TOKEN);
  const found = page.getByRole("status", { name: "What GitHub says" });
  await expect(found.getByRole("definition")).toHaveText([
    "@octo-owner",
    "octo-org/widgets, octo-org/gadgets",
    "Read Metadata, Issues, Pull requests, Contents, Actions and Commit statuses",
    "octo-org/widgets",
  ]);
  await page.getByRole("button", { name: "Connect GitHub" }).click();

  await expect(
    page.getByText(
      "Connected as @octo-owner. qbot searches and reads your GitHub issues and pull requests.",
    ),
  ).toBeVisible();
  await expect(page.getByTestId("github-state")).toHaveText("Connected");
  await expect(page.getByRole("definition")).toHaveText([
    "@octo-owner",
    "octo-org/widgets, octo-org/gadgets",
    "Read Metadata, Issues, Pull requests, Contents, Actions and Commit statuses",
    "octo-org/widgets",
    "Not connected",
  ]);
  // The token is never shown again, and the page never held it.
  expect(await page.content()).not.toContain(TOKEN);
  await page.reload();
  await expect(page.getByTestId("github-state")).toHaveText("Connected");

  const search = await ask(
    page,
    "look up github: repo:octo-org/widgets is:pr is:open",
  );
  await expect(search).toContainText(
    "PR octo-org/widgets#14 Fix the crash on empty input (open, by sam)",
  );
  await expect(search).toContainText(
    "PR octo-org/widgets#15 Add a dark theme (open, by lee)",
  );

  const ci = await ask(page, "look up github ci: octo-org/widgets#14");
  await expect(ci).toContainText("CI for octo-org/widgets PR #14: failure");
  await expect(ci).toContainText(
    "test https://github.com/octo-org/widgets/runs/202",
  );
});

test("a notifications token is checked and kept once GitHub is connected", async ({
  page,
}) => {
  await openGitHub(page);
  const notifications = page.getByRole("region", {
    name: "GitHub notifications",
  });
  await notifications
    .getByLabel("Classic token, notifications scope only")
    .fill(CLASSIC);
  await notifications.getByRole("button", { name: "Check and save" }).click();
  await expect(notifications.getByRole("alert")).toHaveText(
    "This token can do more than read notifications (repo). Make a new classic token with only the notifications scope.",
  );

  await notifications
    .getByLabel("Classic token, notifications scope only")
    .fill(NOTIFY);
  await notifications.getByRole("button", { name: "Check and save" }).click();
  await expect(
    notifications.getByRole("button", { name: "Remove notifications token" }),
  ).toBeVisible();
  await expect(page.getByRole("definition").last()).toHaveText(
    "Review requests and mentions",
  );
});

test("Disconnect deletes the tokens, and qbot then says GitHub isn't connected", async ({
  page,
}) => {
  await openGitHub(page);
  await page.getByRole("button", { name: "Disconnect…" }).click();
  await page
    .getByRole("group", { name: "Disconnect GitHub?" })
    .getByRole("button", { name: "Disconnect GitHub" })
    .click();
  await expect(page.getByTestId("github-state")).toHaveText("Not connected");

  await page.goto("/settings/secrets");
  await expect(page.getByText("No secrets yet.")).toBeVisible();

  const answer = await ask(page, "look up github: crash is:issue");
  await expect(answer).toContainText(
    "GitHub isn't connected, so I can't search issues and pull requests.",
  );
});
