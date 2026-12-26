import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import type { Note } from "./notes";
import NotesPage from "./page";

const saved: Note = {
  id: "n1",
  title: "Wi-Fi at the cabin",
  text: "Network **cabin-5g**",
  createdAt: "2026-12-19T09:00:00+00:00",
  updatedAt: "2026-12-19T09:00:00+00:00",
  attachments: [{ id: "a1", name: "router.png", kind: "image", mimeType: "image/png", size: 10, caption: "The router" }],
};

/** A fake qbot API: answers each call from `routes` by "METHOD path", recording the calls. */
function serve(routes: Record<string, (body: unknown) => [number, unknown]>) {
  const calls: { key: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      const key = `${init?.method ?? "GET"} ${input.split("?")[0]}`;
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : init?.body;
      calls.push({ key, body });
      const route = routes[key];
      const [status, answer] = route ? route(body) : [404, { detail: "Not found." }];
      return new Response(answer === undefined ? null : JSON.stringify(answer), { status });
    }),
  );
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

test("with no Notes it says so, and how to add one", async () => {
  serve({ "GET /api/notes": () => [200, { notes: [], total: 0 }] });

  render(<NotesPage />, { wrapper: MemoryRouter });

  expect(await screen.findByText("No Notes yet. Save something for qbot to recall with New Note.")).toBeTruthy();
});

test("a Note opens with its text and captioned files", async () => {
  serve({ "GET /api/notes": () => [200, { notes: [saved], total: 1 }] });
  render(<NotesPage />, { wrapper: MemoryRouter });

  fireEvent.click(await screen.findByRole("button", { name: /Wi-Fi at the cabin/ }));

  const article = screen.getByRole("article", { name: "Wi-Fi at the cabin" });
  expect(within(article).getByTestId("note-text").textContent).toBe("Network cabin-5g");
  const image = within(article).getByRole("img", { name: "The router" });
  expect(image.getAttribute("src")).toBe("/api/notes/n1/attachments/a1");
  expect(within(article).getByText("router.png · The router")).toBeTruthy();
});

test("a new Note is saved, then shown", async () => {
  const calls = serve({
    "GET /api/notes": () => [200, { notes: [], total: 0 }],
    "POST /api/notes": () => [201, { ...saved, attachments: [] }],
  });
  render(<NotesPage />, { wrapper: MemoryRouter });
  fireEvent.click(screen.getByRole("button", { name: "New Note" }));

  const form = screen.getByRole("form", { name: "New Note" });
  fireEvent.change(within(form).getByLabelText("Title"), { target: { value: "Wi-Fi at the cabin" } });
  fireEvent.change(within(form).getByLabelText("Text (Markdown; links work)"), { target: { value: "Network **cabin-5g**" } });
  fireEvent.click(within(form).getByRole("button", { name: "Save Note" }));

  expect(await screen.findByRole("article", { name: "Wi-Fi at the cabin" })).toBeTruthy();
  expect(calls.find((call) => call.key === "POST /api/notes")?.body).toEqual({ title: "Wi-Fi at the cabin", text: "Network **cabin-5g**" });
});

test("a file a Note can't take is refused when picked, in the server's words", async () => {
  serve({ "GET /api/notes": () => [200, { notes: [], total: 0 }] });
  render(<NotesPage />, { wrapper: MemoryRouter });
  fireEvent.click(screen.getByRole("button", { name: "New Note" }));

  const input = screen.getByLabelText("Add images, audio or video (up to 25 MB each)");
  fireEvent.change(input, { target: { files: [new File(["%PDF"], "notes.pdf", { type: "application/pdf" })] } });

  expect(screen.getByRole("alert").textContent).toMatch(/^notes\.pdf is an unsupported type \(application\/pdf\)\. Accepted types: image\/png, /);
  expect(screen.queryByRole("list", { name: "Files" })).toBeNull();
});

test("a failed save keeps the form and says why", async () => {
  serve({
    "GET /api/notes": () => [200, { notes: [saved], total: 1 }],
    "PATCH /api/notes/n1": () => [422, { detail: "A title can be at most 200 characters." }],
  });
  render(<NotesPage />, { wrapper: MemoryRouter });
  fireEvent.click(await screen.findByRole("button", { name: /Wi-Fi at the cabin/ }));
  fireEvent.click(screen.getByRole("button", { name: "Edit" }));
  fireEvent.click(screen.getByRole("button", { name: "Save Note" }));

  await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("A title can be at most 200 characters."));
  expect(screen.getByRole("form", { name: "Edit “Wi-Fi at the cabin”" })).toBeTruthy();
});

const groceries: Note = {
  id: "l1",
  title: "groceries",
  text: "",
  createdAt: "2026-12-19T09:00:00+00:00",
  updatedAt: "2026-12-19T09:00:00+00:00",
  attachments: [],
  items: [
    { id: "i1", text: "milk", done: false, addedByQbot: false },
    { id: "i2", text: "eggs", done: true, addedByQbot: true },
    { id: "i3", key: "bub", value: "1234", addedByQbot: false },
  ],
};

test("a List shows its entries in a table, its open items, and its ticked ones under Done", async () => {
  const calls = serve({
    "GET /api/notes": () => [200, { notes: [groceries], total: 1 }],
    "PATCH /api/lists/l1": () => [200, { ...groceries, items: groceries.items?.filter((item) => item.id !== "i2") }],
  });
  render(<NotesPage />, { wrapper: MemoryRouter });

  fireEvent.click(await screen.findByRole("button", { name: /groceries/ }));

  expect(within(screen.getByRole("list", { name: "Notes" })).getByRole("button").textContent).toContain("List · 1 open, 1 entry");
  const list = screen.getByRole("article", { name: "groceries" });
  expect((within(list).getByLabelText("Value of bub") as HTMLInputElement).value).toBe("1234");
  expect(within(within(list).getByRole("list", { name: "Items" })).getByRole("checkbox", { name: "milk" })).toBeTruthy();
  expect(within(list).getByRole("heading", { name: "Done (1)" })).toBeTruthy();
  expect(within(list).getByText("added by qbot")).toBeTruthy();

  fireEvent.click(within(list).getByRole("button", { name: "Clear done" }));

  await waitFor(() => expect(within(list).queryByRole("heading", { name: "Done (1)" })).toBeNull());
  expect(calls.find((call) => call.key === "PATCH /api/lists/l1")?.body).toEqual({ change: { type: "clear" } });
});

test("?note= opens the Note the chat saved", async () => {
  const saved = { ...groceries, id: "n9", title: "Dentist on Friday", text: "Dentist on Friday\nbring the forms", items: null };
  serve({
    "GET /api/notes": () => [200, { notes: [], total: 0 }],
    "GET /api/notes/n9": () => [200, saved],
  });
  render(
    <MemoryRouter initialEntries={["/notes?note=n9"]}>
      <NotesPage />
    </MemoryRouter>,
  );

  expect(await screen.findByRole("heading", { name: "Dentist on Friday" })).toBeTruthy();
});

test("?list= opens a List, and &delete=1 asks Delete or Keep at once", async () => {
  serve({
    "GET /api/notes": () => [200, { notes: [groceries], total: 1 }],
    "GET /api/notes/l1": () => [200, groceries],
  });
  render(
    <MemoryRouter initialEntries={["/notes?list=l1&delete=1"]}>
      <NotesPage />
    </MemoryRouter>,
  );

  const question = await screen.findByRole("group", { name: "Delete “groceries”?" });
  expect(question.textContent).toContain("Delete groceries and its 3 items?");
  expect(within(question).getByRole("button", { name: "Keep" })).toBeTruthy();
});
