import { expect, test } from "vitest";
import { isActiveNavItem, NAV_ITEMS, SETTINGS_ITEM } from "./nav-items";

test("a place's own pages mark it, and only it", () => {
  const notes = NAV_ITEMS.find((item) => item.label === "Notes")!;

  expect(isActiveNavItem(notes, "/notes")).toBe(true);
  expect(isActiveNavItem(notes, "/notes/12")).toBe(true);
  expect(isActiveNavItem(notes, "/notesx")).toBe(false);
  expect(isActiveNavItem(SETTINGS_ITEM, "/settings/secrets")).toBe(true);
});
