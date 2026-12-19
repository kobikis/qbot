import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, test, vi } from "vitest";
import { App } from "./App";

function answer(state: { owner: boolean; passkey: boolean; signedIn: boolean }) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify(state), { status: 200 })),
  );
}

function renderAt(path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

afterEach(() => vi.unstubAllGlobals());

test("on first visit it asks for a passkey", async () => {
  answer({ owner: false, passkey: false, signedIn: false });

  renderAt("/");

  expect(await screen.findByRole("heading", { name: "Welcome to qbot" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Register a passkey" })).toBeTruthy();
});

test("signed out, it offers the passkey and the recovery code", async () => {
  answer({ owner: true, passkey: true, signedIn: false });

  renderAt("/notes");

  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Use your recovery code" })).toBeTruthy();
});

test("signed in after a recovery, it asks for a new passkey", async () => {
  answer({ owner: true, passkey: false, signedIn: true });

  renderAt("/");

  expect(await screen.findByRole("heading", { name: "Register a new passkey" })).toBeTruthy();
});

test("signed in, the shell shows every place", async () => {
  answer({ owner: true, passkey: true, signedIn: true });

  renderAt("/notes");

  const nav = await screen.findByRole("navigation", { name: "Main" });
  const places = [...nav.querySelectorAll("a")].map((link) => link.textContent);
  expect(places).toEqual(["Chat", "Notes", "To-dos", "Schedules", "Watches", "Inbox", "Skills", "Settings"]);
  expect(screen.getByRole("heading", { level: 1, name: "Notes" })).toBeTruthy();
});
