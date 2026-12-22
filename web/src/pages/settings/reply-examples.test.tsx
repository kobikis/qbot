import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import type { ReplyExample } from "./reply-examples";
import { section } from "./sections/memory";

const lunch: ReplyExample = {
  id: "e1",
  to: "Dana <dana@x.com>",
  subject: "Re: Lunch",
  draft: "Thursday works. See you at noon.",
  sent: "Thursday is great!",
  keptAt: "2026-12-21T09:00:00+00:00",
};
const rent: ReplyExample = { ...lunch, id: "e2", subject: "Re: Rent", draft: "I'll pay Friday.", sent: "Paid today." };

/** A fake qbot API: answers each call from `routes` by "METHOD path", recording the calls. */
function serve(routes: Record<string, () => [number, unknown]>) {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      const key = `${init?.method ?? "GET"} ${input.split("?")[0]}`;
      calls.push(key);
      const route = routes[key];
      const [status, answer] = route ? route() : [404, { detail: "Not found." }];
      return new Response(answer === undefined ? null : JSON.stringify(answer), { status });
    }),
  );
  return calls;
}

function memory(paused = false) {
  return { "GET /api/memory": (): [number, unknown] => [200, { entries: [], total: 0, paused }] };
}

const Memory = section.Component;

afterEach(() => vi.unstubAllGlobals());

test("Settings → Memory lists the Reply examples, newest first, each draft beside what was sent", async () => {
  serve({ ...memory(), "GET /api/replies/examples": () => [200, { examples: [rent, lunch], paused: false }] });

  render(<Memory />, { wrapper: MemoryRouter });

  const list = await screen.findByRole("list", { name: "Reply examples" });
  const rows = within(list).getAllByRole("listitem");
  expect(rows.map((row) => row.getAttribute("aria-label"))).toEqual(["To Dana <dana@x.com>: Re: Rent", "To Dana <dana@x.com>: Re: Lunch"]);
  const older = within(list).getByRole("listitem", { name: "To Dana <dana@x.com>: Re: Lunch" });
  expect(within(older).getByTestId("example-draft").textContent).toBe("Thursday works. See you at noon.");
  expect(within(older).getByTestId("example-sent").textContent).toBe("Thursday is great!");
});

test("with none it says so, and while Memory is paused it says none is kept", async () => {
  serve({ ...memory(true), "GET /api/replies/examples": () => [200, { examples: [], paused: true }] });

  render(<Memory />, { wrapper: MemoryRouter });

  expect(await screen.findByText("No examples yet.")).toBeTruthy();
  expect(await screen.findByText(/Memory is paused: no new example is kept\./)).toBeTruthy();
});

test("Forget removes one example", async () => {
  let listed = [rent, lunch];
  const calls = serve({
    ...memory(),
    "GET /api/replies/examples": () => [200, { examples: listed, paused: false }],
    "DELETE /api/replies/examples/e1": () => {
      listed = [rent];
      return [204, undefined];
    },
  });
  render(<Memory />, { wrapper: MemoryRouter });

  fireEvent.click(await screen.findByRole("button", { name: "Forget “To Dana <dana@x.com>: Re: Lunch”" }));

  await waitFor(() => expect(screen.queryByRole("listitem", { name: "To Dana <dana@x.com>: Re: Lunch" })).toBeNull());
  expect(calls).toContain("DELETE /api/replies/examples/e1");
  expect(screen.getByRole("listitem", { name: "To Dana <dana@x.com>: Re: Rent" })).toBeTruthy();
});

test("Forget all asks first, then removes every one", async () => {
  let listed = [rent, lunch];
  const calls = serve({
    ...memory(),
    "GET /api/replies/examples": () => [200, { examples: listed, paused: false }],
    "DELETE /api/replies/examples": () => {
      listed = [];
      return [200, { forgotten: 2 }];
    },
  });
  render(<Memory />, { wrapper: MemoryRouter });

  fireEvent.click(await screen.findByRole("button", { name: "Forget all examples…" }));
  const asking = screen.getByRole("group", { name: "Forget all reply examples?" });
  expect(asking.textContent).toContain("Forget all 2 examples? qbot drafts without them.");
  expect(calls).not.toContain("DELETE /api/replies/examples");
  fireEvent.click(within(asking).getByRole("button", { name: "Forget all" }));

  expect(await screen.findByText("No examples yet.")).toBeTruthy();
  expect(calls).toContain("DELETE /api/replies/examples");
});

test("Memory's Forget everything forgets the examples too, even with no memories", async () => {
  let listed = [rent, lunch];
  const calls = serve({
    ...memory(),
    "GET /api/replies/examples": () => [200, { examples: listed, paused: false }],
    "DELETE /api/memory": () => {
      listed = [];
      return [200, { forgotten: 0, replyExamples: 2 }];
    },
  });
  render(<Memory />, { wrapper: MemoryRouter });
  await screen.findByRole("list", { name: "Reply examples" });

  fireEvent.click(screen.getByRole("button", { name: "Forget everything…" }));
  const form = screen.getByRole("form", { name: "Forget everything" });
  expect(form.textContent).toContain("qbot forgets every Task it remembers and every Reply example");
  fireEvent.change(within(form).getByLabelText("Type forget to confirm"), { target: { value: "forget" } });
  fireEvent.click(within(form).getByRole("button", { name: "Forget everything" }));

  expect(await screen.findByText("No examples yet.")).toBeTruthy();
  expect(calls).toContain("DELETE /api/memory");
  expect(calls).not.toContain("DELETE /api/replies/examples");
});

test("with no memories and no examples, Forget everything has nothing to do", async () => {
  serve({ ...memory(), "GET /api/replies/examples": () => [200, { examples: [], paused: false }] });
  render(<Memory />, { wrapper: MemoryRouter });

  await screen.findByText("No examples yet.");

  expect((screen.getByRole("button", { name: "Forget everything…" }) as HTMLButtonElement).disabled).toBe(true);
});
