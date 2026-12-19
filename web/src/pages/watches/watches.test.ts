import { describe, expect, it } from "vitest";
import { madeInText, watchesSummary, type Watch } from "./watches";

const watch: Watch = {
  number: 1,
  name: "Invoices from Dana",
  status: "active",
  statusText: "Active",
  sourceText: "Gmail: from:dana@x.com subject:invoice",
  thenText: "tell me",
  madeIn: "slack",
  createdAt: "2026-12-03T05:00:00+00:00",
  lastCheckedAt: null,
  lastFired: null,
  lastError: null,
  failing: false,
  proposalId: null,
};

describe("the Watches page's words", () => {
  it("counts the watches, and those waiting for approval", () => {
    expect(watchesSummary([])).toBe("No watches");
    expect(watchesSummary([watch])).toBe("1 watch");
    expect(watchesSummary([watch, { ...watch, number: 2, status: "waiting" }])).toBe("2 watches · 1 waiting for approval");
  });

  it("says where a watch was asked for", () => {
    expect(madeInText(watch)).toBe("asked for in Slack");
    expect(madeInText({ madeIn: "web" })).toBe("asked for in the chat");
  });
});
