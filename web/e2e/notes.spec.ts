import { expect, test, type Page } from "@playwright/test";

// A real 1×1 PNG, so the browser shows it.
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");

/** A word no other test's Note holds, so parallel tests don't find each other's Notes. */
const unique = (stem: string) => `${stem}${test.info().workerIndex}x${Date.now()}`;

async function newNote(page: Page, title: string, text: string, file?: { name: string; caption: string }) {
  await page.goto("/notes");
  await page.getByRole("button", { name: "New Note" }).click();
  const form = page.getByRole("form", { name: "New Note" });
  await form.getByLabel("Title").fill(title);
  await form.getByLabel("Text (Markdown; links work)").fill(text);
  if (file) {
    await form.getByLabel("Add images, audio or video (up to 25 MB each)").setInputFiles({ name: file.name, mimeType: "image/png", buffer: PNG });
    await form.getByLabel(`Caption for ${file.name}`).fill(file.caption);
  }
  await form.getByRole("button", { name: "Save Note" }).click();
  await expect(page.getByRole("article", { name: title })).toBeVisible();
}

test("a Note with an image is saved, then a Task recalls it, image and all", async ({ page }) => {
  const word = unique("cabin");
  const title = `Wi-Fi at the ${word}`;
  await newNote(page, title, "Network **pine-5g**, password on the fridge.", { name: "router.png", caption: "The router's label" });

  const note = page.getByRole("article", { name: title });
  await expect(note.getByTestId("note-text").locator("strong")).toHaveText("pine-5g");
  const image = note.getByRole("img", { name: "The router's label" });
  await expect(image).toBeVisible();
  expect(await image.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(1);

  await page.goto("/chat");
  const question = `recall notes: ${word}`;
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in \d+s$/, { timeout: 15_000 });
  const answer = task.getByTestId("task-answer");
  await expect(answer).toContainText("From your Notes (1 image seen):");
  await expect(answer).toContainText(title);
  await expect(answer).toContainText("password on the fridge");
  await expect(answer).toContainText("router.png (image 1, below): The router's label");
  await task.getByTestId("task-steps").locator("summary").click();
  await expect(task.getByTestId("task-steps").getByRole("listitem").first()).toHaveText("Searching your Notes");
});

test("search finds a Note by a Hebrew word without its prefix, and by a singular", async ({ page }) => {
  const word = unique("receipt");
  await newNote(page, `שאלון ${word}`, "והשאלון מולא, batteries included");

  const search = page.getByRole("searchbox", { name: "Search Notes" });
  for (const words of ["בשאלון", "battery"]) {
    await search.fill(`${words} ${word}`);
    await expect(page.getByRole("list", { name: "Notes" }).getByRole("button").first()).toContainText(`שאלון ${word}`);
  }
  await search.fill(`nothing${word}`);
  await expect(page.getByText("No Notes match.")).toBeVisible();
});

test("a Note is edited, its file captioned and removed, then deleted", async ({ page }) => {
  const word = unique("garden");
  await newNote(page, word, "Tomatoes", { name: "bed.png", caption: "" });

  await page.getByRole("button", { name: "Edit" }).click();
  const form = page.getByRole("form", { name: `Edit “${word}”` });
  await form.getByLabel("Text (Markdown; links work)").fill("Tomatoes and basil");
  await form.getByLabel("Caption for bed.png").fill("The raised bed");
  await form.getByRole("button", { name: "Save Note" }).click();
  const note = page.getByRole("article", { name: word });
  await expect(note.getByTestId("note-text")).toHaveText("Tomatoes and basil");
  await expect(note.getByText("bed.png · The raised bed")).toBeVisible();

  await note.getByRole("button", { name: "Edit" }).click();
  await page.getByRole("button", { name: "Remove bed.png" }).click();
  await page.getByRole("button", { name: "Save Note" }).click();
  await expect(note.getByRole("list", { name: "Attachments" })).toHaveCount(0);

  await note.getByRole("button", { name: `Delete “${word}”…` }).click();
  await page.getByRole("group", { name: `Delete “${word}”?` }).getByRole("button", { name: "Delete" }).click();
  await expect(note).toHaveCount(0);
  await page.getByRole("searchbox", { name: "Search Notes" }).fill(word);
  await expect(page.getByText("No Notes match.")).toBeVisible();
});

test("a photo on a chat message reaches that Task", async ({ page }) => {
  await page.goto("/chat");
  const question = `What is in this photo? (${unique("photo")})`;
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByLabel("Attach files").setInputFiles({ name: "router.png", mimeType: "image/png", buffer: PNG });
  await expect(page.getByRole("list", { name: "Files on this message" })).toContainText("router.png");
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  await expect(page.getByRole("list", { name: "Files on this message" })).toHaveCount(0);
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText(/^Done in \d+s$/, { timeout: 15_000 });
});
