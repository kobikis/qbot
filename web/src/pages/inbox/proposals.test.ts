import { describe, expect, test } from "vitest";
import { ALL, approval, charactersLeft, inboxHref, kindChoices, outcome, shown, waitingSummary } from "./proposals";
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

describe("an editable Proposal with a second button", () => {
  const reply: Proposal = {
    ...proposal("r1", "reply", "Reply"),
    approveLabel: "Send",
    secondLabel: "Save as draft",
    edit: { label: "Body", agentText: "On my way.", maxLength: 10, ownerText: null },
  };

  test("approving sends the button and the Owner's text; other kinds send nothing, as before", () => {
    expect(approval(reply, "second", "Late!")).toEqual({ choice: "second", text: "Late!" });
    expect(approval({ ...reply, edit: null }, "approve", "ignored")).toEqual({ choice: "approve" });
    expect(approval(proposal("1", "fact", "Fact"), "approve", "")).toBeUndefined();
  });

  test("says which button decided it", () => {
    expect(outcome({ ...reply, status: "approved", choice: "second" })).toBe("Approved (Save as draft)");
    expect(outcome({ ...reply, status: "approved", choice: "approve" })).toBe("Approved (Send)");
    expect(outcome({ ...reply, status: "rejected" })).toBe("Rejected");
    expect(outcome(proposal("3", "fact", "Fact", "approved"))).toBe("Approved");
    expect(outcome({ ...proposal("4", "mcp_call", "MCP call", "approved"), always: true })).toBe("Always allowed");
  });

  test("counts characters against the field's cap", () => {
    expect(charactersLeft("On my way.", 10)).toEqual({ words: "10 of 10 characters", over: false });
    expect(charactersLeft("On my way!!", 10).over).toBe(true);
  });

  test("has a page of its own", () => {
    expect(inboxHref("r1")).toBe("/inbox/r1");
  });
});
