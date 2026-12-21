import { describe, expect, it } from "vitest";
import { accountLine, chainLine, type ChainView } from "./shopping";

function chain(overrides: Partial<ChainView> = {}): ChainView {
  return { id: "rami-levy", name: "Rami Levy", storeName: "Store 036", items: 14277, updatedAt: "2026-12-21T16:00:00Z", problem: null, ...overrides };
}

describe("chainLine", () => {
  it("says how many prices a chain has and when they came", () => {
    expect(chainLine(chain(), "Asia/Jerusalem")).toBe("Rami Levy: 14,277 prices, Store 036, updated 21 Dec, 18:00.");
  });

  it("says a chain is being fetched, or why it couldn't be", () => {
    expect(chainLine(chain({ updatedAt: null, items: 0 }))).toBe("Rami Levy: fetching…");
    expect(chainLine(chain({ updatedAt: null, problem: "The price site didn't answer." }))).toBe("Rami Levy: couldn't fetch: The price site didn't answer.");
    expect(chainLine(chain({ problem: "The price site didn't answer." }), "Asia/Jerusalem")).toBe(
      "Rami Levy: 14,277 prices, Store 036, updated 21 Dec, 18:00. The last fetch failed: The price site didn't answer.",
    );
  });
});

describe("accountLine", () => {
  it("names the plan and the searches left", () => {
    expect(accountLine({ plan: "Free Plan", searchesLeft: 97 })).toBe("Free Plan: 97 searches left this month.");
    expect(accountLine({ plan: "Free Plan", searchesLeft: 1 })).toBe("Free Plan: 1 search left this month.");
    expect(accountLine({ plan: "Developer", searchesLeft: null })).toBe("Developer.");
  });
});
