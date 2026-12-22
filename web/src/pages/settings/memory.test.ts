import { describe, expect, it } from "vitest";
import { forgottenWords, memoryPageSummary, memoryTitle, type MemoryEntry, type MemoryPage } from "./memory";

function entry(overrides: Partial<MemoryEntry> = {}): MemoryEntry {
  return {
    id: "t1",
    taskId: "t1",
    at: "2026-12-19T09:00:00Z",
    request: "Which TOML parsers does Python have?",
    content: "tomllib, tomli…",
    failed: false,
    external: false,
    private: false,
    attachments: [],
    source: "From a chat",
    chat: "c1",
    ...overrides,
  };
}

function page(count: number, total: number, paused = false): MemoryPage {
  return { entries: Array.from({ length: count }, (_, n) => entry({ id: `t${n}` })), total, paused };
}

describe("memoryPageSummary", () => {
  it("says when qbot remembers nothing, or nothing matches", () => {
    expect(memoryPageSummary(page(0, 0))).toBe("qbot remembers nothing yet.");
    expect(memoryPageSummary(page(0, 0), " toml ")).toBe("Nothing it remembers matches “toml”.");
  });

  it("counts what it remembers and what matches", () => {
    expect(memoryPageSummary(page(1, 1))).toBe("1 memory.");
    expect(memoryPageSummary(page(3, 3))).toBe("3 memories.");
    expect(memoryPageSummary(page(1, 1), "toml")).toBe("1 memory matches “toml”.");
    expect(memoryPageSummary(page(2, 2), "toml")).toBe("2 memories match “toml”.");
  });

  it("says when a page shows only the newest", () => {
    expect(memoryPageSummary(page(20, 34))).toBe("Showing the newest 20 of 34 memories.");
    expect(memoryPageSummary(page(20, 21), "toml")).toBe("Showing the newest 20 of 21 memories matching “toml”.");
  });

  it("says when memory is paused", () => {
    expect(memoryPageSummary(page(1, 1, true))).toBe("1 memory. Memory is paused: nothing new is remembered.");
  });
});

describe("memoryTitle", () => {
  it("is the request, else the files sent with it", () => {
    expect(memoryTitle(entry())).toBe("Which TOML parsers does Python have?");
    expect(memoryTitle(entry({ request: " ", attachments: ["a.png", "b.ogg"] }))).toBe("a.png, b.ogg");
    expect(memoryTitle(entry({ request: "" }))).toBe("A Task");
  });
});

describe("forgottenWords", () => {
  it("names the Reply examples only when there were any", () => {
    expect(forgottenWords(1, 0)).toBe("Forgot 1 memory");
    expect(forgottenWords(3, 1)).toBe("Forgot 3 memories and 1 Reply example");
    expect(forgottenWords(0, 2)).toBe("Forgot 0 memories and 2 Reply examples");
  });
});
