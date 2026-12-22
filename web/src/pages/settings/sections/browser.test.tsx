import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { section } from "./browser";

/** A fake qbot API: the Browser's setting, kept as the app keeps it; records each call. */
function serve(enabled: boolean, failPut = false) {
  const calls: string[] = [];
  let current = enabled;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? "GET"} ${input}${init?.body ? ` ${String(init.body)}` : ""}`);
      if (init?.method === "PUT") {
        if (failPut) return new Response(JSON.stringify({ detail: "No." }), { status: 500 });
        current = (JSON.parse(String(init.body)) as { enabled: boolean }).enabled;
      }
      return new Response(JSON.stringify({ enabled: current }), { status: 200 });
    }),
  );
  return calls;
}

const BrowserSettings = section.Component;

afterEach(() => vi.unstubAllGlobals());

test("Settings → Browser is one switch, off until the Owner turns it on", async () => {
  const calls = serve(false);
  render(<BrowserSettings />);

  const toggle = await screen.findByRole("switch", { name: "Use the Browser" });
  await waitFor(() => expect(toggle.hasAttribute("disabled")).toBe(false));
  expect(toggle.getAttribute("aria-checked")).toBe("false");
  expect(screen.getByText("Off: qbot answers without it.")).toBeTruthy();

  fireEvent.click(toggle);

  await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("true"));
  expect(calls).toEqual(["GET /api/browser", 'PUT /api/browser {"enabled":true}']);
  expect(screen.getByText(/a new Conversation opens it again/)).toBeTruthy();
  expect(section).toMatchObject({ id: "browser", title: "Browser" });
});

test("a change qbot refuses leaves the switch as it was", async () => {
  serve(true, true);
  render(<BrowserSettings />);

  const toggle = await screen.findByRole("switch", { name: "Use the Browser" });
  await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("true"));
  fireEvent.click(toggle);

  await waitFor(() => expect(toggle.hasAttribute("disabled")).toBe(false));
  expect(toggle.getAttribute("aria-checked")).toBe("true");
});
