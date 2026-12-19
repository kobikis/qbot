import { describe, expect, test } from "vitest";
import { ALL, kindChoices, shown, waitingSummary } from "./proposals";
import type { Proposal } from "./proposals";

const proposal = (id: string, kind: string, kindLabel: string, status: Proposal["status"] = "waiting"): Proposal => ({
  id,
  kind,
  kindLabel,
  approveLabel: "Approve",
  title: `Proposal ${id}`,
  detail: "",
  status,
  createdAt: "2026-12-19T09:00:00+00:00",
  decidedAt: status === "waiting" ? null : "2026-12-19T09:05:00+00:00",
  taskId: "t1",
  taskText: "Do it",
  conversationId: "c1",
});

const listed = [proposal("1", "fact", "Fact"), proposal("2", "skill", "Skill"), proposal("3", "fact", "Fact", "approved")];

describe("the Inbox's filter", () => {
  test("offers All, then each kind in the list once, in the order they come", () => {
    expect(kindChoices(listed)).toEqual([
      { value: ALL, label: "All" },
      { value: "fact", label: "Fact" },
      { value: "skill", label: "Skill" },
    ]);
    expect(kindChoices([])).toEqual([{ value: ALL, label: "All" }]);
  });

  test("shows one kind's Proposals, waiting and decided, or all of them", () => {
    expect(shown(listed, "fact").map((p) => p.id)).toEqual(["1", "3"]);
    expect(shown(listed, ALL)).toHaveLength(3);
  });
});

describe("the Inbox's summary", () => {
  test("counts what waits for the Owner", () => {
    expect(waitingSummary(listed)).toBe("2 waiting");
    expect(waitingSummary([proposal("1", "fact", "Fact")])).toBe("1 waiting");
    expect(waitingSummary([proposal("3", "fact", "Fact", "rejected")])).toBe("Nothing waiting");
  });
});
