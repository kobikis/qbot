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

test("Hebrew text sits on the right: its lists, tables and figures too; English stays on the left", async ({ page }) => {
  const title = unique("אימון");
  const text = [
    "RDL, סקוואט ולחיצת חזה: פול-בודי 3 פעמים בשבוע.",
    "",
    "- חימום של 3–5 דקות",
    "",
    "| תרגיל | סטים × חזרות |",
    "|---|---|",
    "| סקוואט | 3×5–6 |",
    "",
    "```",
    "uv run qbot",
    "```",
  ].join("\n");
  await newNote(page, title, text);

  const note = page.getByRole("article", { name: title }).getByTestId("note-text");
  await expect(note).toHaveCSS("direction", "rtl");
  // The first paragraph opens with English, and its line still starts on the right.
  const gap = await note.locator("p").first().evaluate((paragraph) => {
    const range = document.createRange();
    range.selectNodeContents(paragraph);
    return paragraph.getBoundingClientRect().right - range.getBoundingClientRect().right;
  });
  expect(gap).toBeLessThan(2);
  const exercise = (await note.getByRole("columnheader", { name: "תרגיל" }).boundingBox())!;
  const sets = (await note.getByRole("columnheader", { name: "סטים × חזרות" }).boundingBox())!;
  expect(exercise.x).toBeGreaterThan(sets.x);
  await expect(note.getByRole("columnheader", { name: "תרגיל" })).toHaveCSS("text-align", "start");
  // `3×5–6` is drawn in the order it is written, not turned around.
  const figures = note.getByRole("cell", { name: "3×5–6" }).locator("span");
  const [first, last] = await figures.evaluate((span) => {
    const at = (index: number) => {
      const range = document.createRange();
      range.setStart(span.firstChild!, index);
      range.setEnd(span.firstChild!, index + 1);
      return range.getBoundingClientRect().left;
    };
    return [at(0), at(4)];
  });
  expect(first).toBeLessThan(last!);
  await expect(note.locator("pre")).toHaveCSS("direction", "ltr");

  const english = unique("Lisbon");
  await newNote(page, english, "Pack light. The word שלום means hello.");
  await expect(page.getByRole("article", { name: english }).getByTestId("note-text")).toHaveCSS("direction", "ltr");
});

test("qbot proposes several Notes at once; Save in the Inbox keeps them", async ({ page }) => {
  const word = unique("dump");
  const question = `Propose notes: Cabin ${word} = A hammock between the pines | Book ${word} = A detective who can't lie`;
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(question);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const task = page.getByRole("listitem", { name: question });
  await expect(task.getByTestId("task-status")).toHaveText("Waiting for your approval in the Inbox", { timeout: 15_000 });

  // Nothing is kept before the Owner says so.
  await page.goto("/notes");
  const notes = page.getByRole("list", { name: "Notes" });
  await page.getByRole("searchbox", { name: "Search Notes" }).fill(word);
  await expect(page.getByText("No Notes match.")).toBeVisible();

  await page.goto("/inbox");
  const waiting = page.getByRole("list", { name: "Waiting proposals" }).getByRole("listitem").filter({ hasText: word });
  await expect(waiting).toHaveCount(1);
  await expect(waiting.getByText(`Save 2 Notes: Cabin ${word}; Book ${word}`)).toBeVisible();
  await expect(waiting.getByTestId("proposal-detail")).toContainText("A detective who can't lie");
  await waiting.getByRole("button", { name: "Save", exact: true }).click();
  const decided = page.getByRole("list", { name: "Decided proposals" }).getByRole("listitem").filter({ hasText: word });
  await expect(decided.getByRole("status")).toHaveText(/^Approved /);

  await page.goto("/notes");
  await expect(notes.getByRole("button", { name: `Book ${word}` })).toBeVisible();
  await notes.getByRole("button", { name: `Cabin ${word}` }).click();
  await expect(page.getByRole("article", { name: `Cabin ${word}` }).getByTestId("note-text")).toHaveText("A hammock between the pines");
});

test("note … in the chat saves a Note and opens it", async ({ page }) => {
  const title = `Dentist ${test.info().workerIndex}x${Date.now()}`;
  await page.goto("/chat");
  await page.getByRole("textbox", { name: "Ask qbot" }).fill(`note ${title}`);
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  await expect(page.getByText(`Saved note: ${title}`)).toBeVisible();
  await expect(page).toHaveURL(/\/notes$/);
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
});
