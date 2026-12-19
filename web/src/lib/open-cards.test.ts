import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { openKey, readRemembered, remember, shownOpen, useOpenCards } from "./open-cards";

describe("whether a card shows open", () => {
  it("follows its default when the Owner never opened or closed it", () => {
    expect(shownOpen(undefined, "", false)).toBe(false);
    expect(shownOpen(undefined, "", true)).toBe(true);
  });

  it("opens by default when it needs the Owner", () => {
    expect(shownOpen(undefined, "not-connected", false)).toBe(true);
  });

  it("stays as the Owner left it", () => {
    expect(shownOpen({ open: true, seen: "" }, "", false)).toBe(true);
    expect(shownOpen({ open: false, seen: "" }, "", true)).toBe(false);
  });

  it("stays closed when the Owner closed it while it already needed them for the same thing", () => {
    expect(shownOpen({ open: false, seen: "review:create_task@v2" }, "review:create_task@v2", false)).toBe(false);
  });

  it("opens anyway when something new needs the Owner since they closed it", () => {
    expect(shownOpen({ open: false, seen: "" }, "needs-attention", false)).toBe(true);
    expect(shownOpen({ open: false, seen: "review:create_task@v2" }, "review:create_task@v3", false)).toBe(true);
  });
});

describe("what the browser remembers", () => {
  beforeEach(() => localStorage.clear());

  it("keys each card by its kind and name", () => {
    expect(openKey("connection", "linear")).toBe("qbot-open:connection:linear");
    expect(openKey("connection-tools", "linear")).toBe("qbot-open:connection-tools:linear");
    expect(openKey("skill", "trip-planner")).toBe("qbot-open:skill:trip-planner");
  });

  it("reads back what it remembered", () => {
    remember("qbot-open:skill:trip", { open: true, seen: "" });
    expect(readRemembered("qbot-open:skill:trip")).toEqual({ open: true, seen: "" });
    expect(readRemembered("qbot-open:skill:other")).toBeUndefined();
  });

  it("ignores anything else stored under the key", () => {
    localStorage.setItem("qbot-open:skill:a", "not json");
    localStorage.setItem("qbot-open:skill:b", JSON.stringify({ open: "yes", seen: "" }));
    localStorage.setItem("qbot-open:skill:c", JSON.stringify({ open: true }));
    expect(readRemembered("qbot-open:skill:a")).toBeUndefined();
    expect(readRemembered("qbot-open:skill:b")).toBeUndefined();
    expect(readRemembered("qbot-open:skill:c")).toBeUndefined();
  });
});

describe("a page's cards", () => {
  beforeEach(() => localStorage.clear());

  it("keep the Owner's choice across a reload, until something new needs them", () => {
    const before = renderHook(() => useOpenCards("connection"));
    expect(before.result.current.isOpen("linear", "")).toBe(false);
    act(() => before.result.current.setOpen("linear", true, ""));
    expect(before.result.current.isOpen("linear", "")).toBe(true);
    act(() => before.result.current.setOpen("github", false, ""));
    before.unmount();

    const after = renderHook(() => useOpenCards("connection"));
    expect(after.result.current.isOpen("linear", "")).toBe(true);
    expect(after.result.current.isOpen("github", "")).toBe(false);
    expect(after.result.current.isOpen("github", "needs-attention")).toBe(true);
    expect(renderHook(() => useOpenCards("skill")).result.current.isOpen("linear", "")).toBe(false);
  });
});
