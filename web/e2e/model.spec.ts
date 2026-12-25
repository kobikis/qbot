import { expect, test, type Page } from "@playwright/test";

// Settings → Model, against the fake Anthropic and fake Ollama in tests/e2e_app.py. A question
// with "[through the gateway]" in it runs on the agent's real Claude or Ollama client, through the
// gateway, so it shows what it ran on and what it cost. The fake Anthropic calls a request harder
// when it has "[harder]" in it. One test, step by step: the model settings are the app's, and
// these steps change them.

const GATEWAY = "[through the gateway]";

/** Asks in a new chat (or the open one, with `inOpenChat`), on the picker's `model` if given. */
async function ask(page: Page, words: string, { model, inOpenChat }: { model?: string; inOpenChat?: boolean } = {}) {
  const question = `${words} ${GATEWAY} (${test.info().workerIndex}-${Date.now()})`;
  if (inOpenChat !== true) await page.goto("/chat");
  if (model !== undefined) await page.getByLabel("Model", { exact: true }).selectOption({ label: model });
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  // A model named at the start (`opus: …`) is taken off the request.
  const task = page.getByRole("listitem", { name: question.replace(/^(haiku|sonnet|opus):\s*/i, "") });
  await expect(task.getByTestId("task-status")).toHaveText(/^(Done in|Failed after) \d+s$/, { timeout: 15_000 });
  return task;
}

async function openModel(page: Page) {
  await page.goto("/settings/model");
  await expect(page.getByRole("heading", { name: "Model" })).toBeVisible();
}

function choice(page: Page, group: "Routine model" | "Model for harder requests" | "Runs on", name: RegExp) {
  return page.getByRole("radiogroup", { name: group }).getByRole("radio", { name });
}

const DEFAULT_SUMMARY = /^Tasks run on Claude Haiku 5\.5, or Sonnet 5\.6 for harder requests, up to \$1 a Task and \$10 a month\./;

test("the models can be checked and switched, each Task shows its model and cost, and the budget and monthly limit hold", async ({ page }) => {
  await test.step("Haiku 5.5 for routine requests, Sonnet 5.6 for harder ones, $1 a Task and $10 a month are the defaults", async () => {
    await openModel(page);
    await expect(page.getByTestId("model-summary")).toHaveText(DEFAULT_SUMMARY);
    await expect(choice(page, "Runs on", /^Claude/)).toHaveAttribute("aria-checked", "true");
    await expect(choice(page, "Routine model", /^Haiku 5\.5/)).toHaveAttribute("aria-checked", "true");
    await expect(choice(page, "Model for harder requests", /^Sonnet 5\.6/)).toHaveAttribute("aria-checked", "true");
    await expect(page.getByLabel("Task budget ($)")).toHaveValue("1");
    await expect(page.getByLabel("Monthly limit ($)")).toHaveValue("10");
    await expect(page.getByTestId("month-spend")).toHaveText(/^This month: \$\d+\.\d\d of \$10$/);
  });

  await test.step("Check asks Claude about a pasted key, and says when it is refused", async () => {
    const key = page.getByLabel("Anthropic API key");
    await key.fill("sk-ant-api03-e2e-pasted");
    await page.getByRole("button", { name: "Check API key" }).click();
    await expect(page.getByRole("status", { name: "API key check" })).toHaveText("API key works. Claude took the API key.");

    await key.fill("sk-ant-api03-refused");
    await page.getByRole("button", { name: "Check API key" }).click();
    await expect(page.getByRole("status", { name: "API key check" })).toHaveText(
      "API key refused. Claude refused the API key: it's wrong or revoked. Make a new one in the Claude Console.",
    );
    await key.fill("");
  });

  await test.step("a routine request runs on the routine model, a harder one on the other, each shown under the answer", async () => {
    const routine = await ask(page, "Does the gateway work?");
    await expect(routine.getByTestId("task-answer")).toHaveText("The gateway works: this answer came from the fake model server.");
    await expect(routine.getByTestId("task-cost")).toHaveText("Haiku 5.5 · under $0.01 · 25.0k tokens");
    const harder = await ask(page, "Plan my quarter [harder]");
    await expect(harder.getByTestId("task-cost")).toHaveText("Sonnet 5.6 · $0.06 · 25.0k tokens");
    await openModel(page);
    await expect(page.getByTestId("month-spend")).toHaveText(/^This month: \$0\.0[6-9] of \$10$/);
  });

  await test.step("the picker next to Ask runs a request on the model picked, and the conversation keeps it", async () => {
    const task = await ask(page, "What's 2 + 2?", { model: "Opus 5.5" });
    await expect(task.getByTestId("task-cost")).toHaveText(/^Opus 5\.5 · /);
    const picker = page.getByLabel("Model", { exact: true });
    await expect(picker).toHaveValue("claude-opus-5-5");
    const followUp = await ask(page, "And 3 + 3?", { inOpenChat: true });
    await expect(followUp.getByTestId("task-cost")).toHaveText(/^Opus 5\.5 · /);
    await page.reload();
    await expect(picker).toHaveValue("claude-opus-5-5");
    await page.getByRole("button", { name: "New chat" }).click();
    await expect(picker).toHaveValue("auto");
    await expect(picker.getByRole("option")).toHaveText(["Auto", "Haiku 5.5", "Sonnet 5.6", "Opus 5.5"]);
  });

  await test.step("switching the routine model takes effect on the next Task", async () => {
    await openModel(page);
    await choice(page, "Routine model", /^Sonnet 5\.6/).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("model-summary")).toHaveText(/^Tasks run on Claude Sonnet 5\.6, or Sonnet 5\.6 for harder requests,/);
    const task = await ask(page, "And on Sonnet?");
    await expect(task.getByTestId("task-cost")).toHaveText("Sonnet 5.6 · $0.06 · 25.0k tokens");
  });

  await test.step("a budget or monthly limit that isn't dollars and cents in bounds is refused", async () => {
    await openModel(page);
    const budget = page.getByLabel("Task budget ($)");
    await budget.fill("lots");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("alert")).toHaveText("The Task budget is a number of dollars, like 1 or 2.50.");
    await budget.fill("0.01");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("alert")).toHaveText("The Task budget is from $0.05 to $20.");
    await budget.fill("1");
    const limit = page.getByLabel("Monthly limit ($)");
    await limit.fill("0.5");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("alert")).toHaveText("The monthly limit is from $1 to $500.");
    await limit.fill("25.50");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("model-summary")).toHaveText(/up to \$1 a Task and \$25\.50 a month\./);
    await expect(page.getByTestId("month-spend")).toHaveText(/ of \$25\.50$/);
  });

  await test.step("a Task over its budget ends with a clear line", async () => {
    await page.getByLabel("Task budget ($)").fill("0.05");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("model-summary")).toHaveText(/up to \$0\.05 a Task and/);

    const task = await ask(page, "Plan my year, and keep going until it's perfect");
    await expect(task.getByTestId("task-status")).toHaveText(/^Failed after \d+s$/);
    await expect(
      task.getByText(
        "qbot stopped this Task at its $0.05 budget, after spending about $0.06. Raise the Task budget in Settings → Model, or ask for less at once.",
      ),
    ).toBeVisible();
    await expect(task.getByTestId("task-cost")).toHaveText("Sonnet 5.6 · $0.06 · 25.0k tokens");
  });

  await test.step("Ollama: Check lists the models on this Mac, tries one, and a Task runs on it; the picker is hidden", async () => {
    await openModel(page);
    await choice(page, "Runs on", /^Local \(Ollama\)/).click();
    await expect(page.getByLabel("Ollama address")).toHaveValue("http://127.0.0.1:11434");
    await page.getByRole("button", { name: "Check Ollama" }).click();
    await expect(page.getByRole("status", { name: "Ollama check" })).toHaveText(
      "Ollama has 2 models on this Mac: qwen3:8b, llama3.2:latest. Pick one, then check again to try it.",
    );
    await expect(page.getByLabel("Local model")).toHaveValue("qwen3:8b");
    await page.getByRole("button", { name: "Check Ollama" }).click();
    await expect(page.getByRole("status", { name: "Ollama check" })).toContainText(
      "qwen3:8b answered a tiny prompt, locally and free. It can use tools, and it reads up to 32,768 tokens at a time.",
    );
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("model-summary")).toHaveText(/^Tasks run on qwen3:8b on Ollama, on this Mac, free\./);

    const task = await ask(page, "Does the local model work?");
    await expect(page.getByLabel("Model", { exact: true })).toHaveCount(0);
    await expect(task.getByTestId("task-answer")).toHaveText("Ollama answered: this came from the fake local model.");
    await expect(task.getByTestId("task-cost")).toHaveText("qwen3:8b on Ollama · free · 300 tokens");

    const named = await ask(page, "opus: Does the local model work?");
    await expect(named.getByTestId("task-status")).toHaveText(/^Failed after \d+s$/);
    await expect(named.getByText("qbot runs on Ollama now. Switch to Claude in Settings → Model to pick a Claude model.")).toBeVisible();
  });

  await test.step("and back to the defaults", async () => {
    await openModel(page);
    await choice(page, "Runs on", /^Claude/).click();
    await choice(page, "Routine model", /^Haiku 5\.5/).click();
    await page.getByLabel("Task budget ($)").fill("1");
    await page.getByLabel("Monthly limit ($)").fill("10");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("model-summary")).toHaveText(DEFAULT_SUMMARY);
  });
});
