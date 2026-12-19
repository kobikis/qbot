import { expect, test, type Page } from "@playwright/test";

// Settings → Model, against the fake Anthropic and fake Ollama in tests/e2e_app.py. A question
// with "[through the gateway]" in it runs on the agent's real Claude or Ollama client, through the
// gateway, so it shows what it ran on and what it cost. One test, step by step: the model settings
// are the app's, and these steps change them.

const GATEWAY = "[through the gateway]";

async function ask(page: Page, words: string) {
  const question = `${words} ${GATEWAY} (${test.info().workerIndex}-${Date.now()})`;
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^(Done in|Failed after) \d+s$/, { timeout: 15_000 });
  return task;
}

async function openModel(page: Page) {
  await page.goto("/settings/model");
  await expect(page.getByRole("heading", { name: "Model" })).toBeVisible();
}

test("the model can be checked and switched, each Task shows its cost, and the budget stops a Task", async ({ page }) => {
  await test.step("Claude Sonnet 5.5 at $1 a Task is the default", async () => {
    await openModel(page);
    await expect(page.getByTestId("model-summary")).toHaveText(/^Tasks run on Claude Sonnet 5\.5, up to \$1 a Task\./);
    await expect(page.getByRole("radio", { name: /^Claude/ })).toHaveAttribute("aria-checked", "true");
    await expect(page.getByLabel("Task budget ($)")).toHaveValue("1");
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

  await test.step("a Task on Claude shows its model and cost under the answer", async () => {
    const task = await ask(page, "Does the gateway work?");
    await expect(task.getByTestId("task-answer")).toHaveText("The gateway works: this answer came from the fake model server.");
    await expect(task.getByTestId("task-cost")).toHaveText("Sonnet 5.5 · $0.06 · 25.0k tokens");
  });

  await test.step("switching to Haiku takes effect on the next Task", async () => {
    await openModel(page);
    await page.getByRole("radio", { name: /^Haiku 5\.5/ }).click();
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("model-summary")).toHaveText(/^Tasks run on Claude Haiku 5\.5, up to \$1 a Task\./);
    const task = await ask(page, "And on Haiku?");
    await expect(task.getByTestId("task-cost")).toHaveText("Haiku 5.5 · under $0.01 · 25.0k tokens");
  });

  await test.step("a budget that isn't dollars and cents in bounds is refused", async () => {
    await openModel(page);
    const budget = page.getByLabel("Task budget ($)");
    await budget.fill("lots");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("alert")).toHaveText("The Task budget is a number of dollars, like 1 or 2.50.");
    await budget.fill("0.01");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("alert")).toHaveText("The Task budget is from $0.05 to $20.");
  });

  await test.step("a Task over its budget ends with a clear line", async () => {
    await page.getByRole("radio", { name: /^Sonnet 5\.5/ }).click();
    await page.getByLabel("Task budget ($)").fill("0.05");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("model-summary")).toHaveText(/^Tasks run on Claude Sonnet 5\.5, up to \$0\.05 a Task\./);

    const task = await ask(page, "Plan my year, and keep going until it's perfect");
    await expect(task.getByTestId("task-status")).toHaveText(/^Failed after \d+s$/);
    await expect(
      task.getByText(
        "qbot stopped this Task at its $0.05 budget, after spending about $0.06. Raise the Task budget in Settings → Model, or ask for less at once.",
      ),
    ).toBeVisible();
    await expect(task.getByTestId("task-cost")).toHaveText("Sonnet 5.5 · $0.06 · 25.0k tokens");
  });

  await test.step("Ollama: Check lists the models on this Mac, tries one, and a Task runs on it", async () => {
    await openModel(page);
    await page.getByRole("radio", { name: /^Local \(Ollama\)/ }).click();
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
    await expect(task.getByTestId("task-answer")).toHaveText("Ollama answered: this came from the fake local model.");
    await expect(task.getByTestId("task-cost")).toHaveText("qwen3:8b on Ollama · free · 300 tokens");
  });

  await test.step("and back to Claude at $1 a Task", async () => {
    await openModel(page);
    await page.getByRole("radio", { name: /^Claude/ }).click();
    await page.getByLabel("Task budget ($)").fill("1");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("model-summary")).toHaveText(/^Tasks run on Claude Sonnet 5\.5, up to \$1 a Task\./);
  });
});
