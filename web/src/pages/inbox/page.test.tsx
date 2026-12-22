import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import InboxPage from "./page";
import type { Proposal } from "./proposals";

const reply: Proposal = {
  id: "r1",
  kind: "reply",
  kindLabel: "Reply",
  approveLabel: "Send",
  secondLabel: "Save as draft",
  choice: null,
  edit: { label: "Body", agentText: "Running late.", maxLength: 20, ownerText: null },
  title: "Reply to Dana",
  detail: "To: Dana",
  status: "waiting",
  createdAt: "2026-12-19T09:00:00+00:00",
  decidedAt: null,
  taskId: "t1",
  taskText: "Reply to Dana",
  conversationId: "c1",
};

const fact: Proposal = {
  ...reply,
  id: "f1",
  kind: "fact",
  kindLabel: "Fact",
  approveLabel: "Remember",
  secondLabel: null,
  edit: null,
  title: "Remember: I like tea",
  detail: "I like tea",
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

function renderAt(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="inbox/*" element={<InboxPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => vi.unstubAllGlobals());

test("an editable Proposal shows a text box with the agent's text, and both buttons", async () => {
  serve({ "GET /api/inbox": () => [200, { proposals: [reply] }] });
  renderAt("/inbox");

  const item = await screen.findByRole("listitem", { name: "Reply to Dana" });
  const box = within(item).getByLabelText("Body");
  expect((box as HTMLTextAreaElement).value).toBe("Running late.");
  expect(within(item).getByText("13 of 20 characters")).toBeTruthy();
  expect(within(item).getAllByRole("button").map((button) => button.textContent)).toEqual(["Send", "Save as draft", "Reject"]);
});

test("approving sends the Owner's edited text and the button pressed", async () => {
  const calls = serve({
    "GET /api/inbox": () => [200, { proposals: [reply] }],
    "POST /api/inbox/r1/approve": () => [200, { ...reply, status: "approved", choice: "second" }],
  });
  renderAt("/inbox");
  const item = await screen.findByRole("listitem", { name: "Reply to Dana" });

  fireEvent.change(within(item).getByLabelText("Body"), { target: { value: "Late! Go ahead." } });
  fireEvent.click(within(item).getByRole("button", { name: "Save as draft" }));

  await waitFor(() => expect(calls.some((call) => call.key === "POST /api/inbox/r1/approve")).toBe(true));
  expect(calls.find((call) => call.key === "POST /api/inbox/r1/approve")?.body).toEqual({ choice: "second", text: "Late! Go ahead." });
});

test("text past the cap shows as too long, and the server's refusal is shown in its words", async () => {
  const calls = serve({
    "GET /api/inbox": () => [200, { proposals: [reply] }],
    "POST /api/inbox/r1/approve": () => [422, { detail: "Body is too long: 25 characters, and the most it may be is 20." }],
  });
  renderAt("/inbox");
  const item = await screen.findByRole("listitem", { name: "Reply to Dana" });

  fireEvent.change(within(item).getByLabelText("Body"), { target: { value: "x".repeat(25) } });
  expect(within(item).getByText("25 of 20 characters")).toBeTruthy();
  expect(within(item).getByLabelText("Body").getAttribute("aria-invalid")).toBe("true");
  fireEvent.click(within(item).getByRole("button", { name: "Send" }));

  await waitFor(() => expect(calls.filter((call) => call.key === "GET /api/inbox")).toHaveLength(2));
  expect(calls.find((call) => call.key === "POST /api/inbox/r1/approve")?.body).toEqual({ choice: "approve", text: "x".repeat(25) });
  // Still waiting, with what the Owner wrote kept in the box.
  expect((within(item).getByLabelText("Body") as HTMLTextAreaElement).value).toBe("x".repeat(25));
});

test("a kind with neither looks as before: no text box, and approving sends no body", async () => {
  const calls = serve({
    "GET /api/inbox": () => [200, { proposals: [fact] }],
    "POST /api/inbox/f1/approve": () => [200, { ...fact, status: "approved" }],
  });
  renderAt("/inbox");
  const item = await screen.findByRole("listitem", { name: "Remember: I like tea" });

  expect(within(item).queryByRole("textbox")).toBeNull();
  expect(within(item).getAllByRole("button").map((button) => button.textContent)).toEqual(["Remember", "Reject"]);
  fireEvent.click(within(item).getByRole("button", { name: "Remember" }));

  await waitFor(() => expect(calls.some((call) => call.key === "POST /api/inbox/f1/approve")).toBe(true));
  expect(calls.find((call) => call.key === "POST /api/inbox/f1/approve")?.body).toBeUndefined();
});

test("one Proposal has a page of its own, and a decided one shows the text that ran", async () => {
  serve({
    "GET /api/inbox/r1": () => [
      200,
      {
        ...reply,
        status: "approved",
        choice: "approve",
        decidedAt: "2026-12-19T09:05:00+00:00",
        edit: { ...reply.edit, ownerText: "Late! Go ahead." },
      },
    ],
  });
  renderAt("/inbox/r1");

  const item = await screen.findByRole("listitem", { name: "Reply to Dana" });
  expect(within(item).getByTestId("proposal-edit").textContent).toBe("Late! Go ahead.");
  expect(within(item).getByText("Body (as you edited it)")).toBeTruthy();
  expect(within(item).getByRole("status").textContent).toMatch(/^Approved \(Send\) /);
  expect(within(item).queryByRole("textbox")).toBeNull();
  expect(screen.getByRole("link", { name: "All of the Inbox" }).getAttribute("href")).toBe("/inbox");
});
