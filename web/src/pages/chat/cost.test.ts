import { describe, expect, test } from "vitest";
import { costBreakdown, costLine, usd } from "./cost";

const cost = { usd: 0.058, inputTokens: 24_000, outputTokens: 1_000, cacheWriteTokens: 0, cacheReadTokens: 0 };

describe("what a Task ran on and cost, under its answer", () => {
  test("names the model, the estimated cost and the tokens", () => {
    expect(costLine({ model: "Sonnet 5.6", cost })).toBe("Sonnet 5.6 · $0.06 · 25.0k tokens");
  });

  test("says a local model is free", () => {
    const local = { usd: 0, inputTokens: 240, outputTokens: 60, cacheWriteTokens: 0, cacheReadTokens: 0 };
    expect(costLine({ model: "qwen3:8b on Ollama", cost: local })).toBe("qwen3:8b on Ollama · free · 300 tokens");
  });

  test("shows the model alone before anything was counted, and nothing for a Task that never started", () => {
    expect(costLine({ model: "Haiku 5.5", cost: null })).toBe("Haiku 5.5");
    expect(costLine({ model: null, cost: null })).toBeUndefined();
    expect(costLine({})).toBeUndefined();
  });

  test("rounds dollars to cents, but never calls a paid Task $0.00", () => {
    expect(usd(1.234)).toBe("$1.23");
    expect(usd(0.0004)).toBe("under $0.01");
    expect(usd(2.1)).toBe("$2.10");
  });

  test("counts millions of tokens", () => {
    expect(costLine({ model: "Opus 5.5", cost: { ...cost, cacheReadTokens: 1_975_000 } })).toBe("Opus 5.5 · $0.06 · 2.0M tokens");
  });

  test("breaks the tokens down for a tooltip", () => {
    expect(costBreakdown({ ...cost, cacheWriteTokens: 3, cacheReadTokens: 4 })).toBe(
      "Estimated cost; input 24000, output 1000, cache write 3, cache read 4",
    );
  });
});
