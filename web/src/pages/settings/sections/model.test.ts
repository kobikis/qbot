import { expect, test } from "vitest";
import { modelSummary, monthSpend, type ModelView } from "./model";

const model: ModelView = {
  provider: "anthropic",
  routineModel: "claude-haiku-5-5",
  harderModel: "claude-sonnet-5-6",
  taskBudgetUsd: 1,
  monthlyLimitUsd: 10,
  monthSpentUsd: 3.2678,
  ollamaUrl: "http://127.0.0.1:11434",
  ollamaModel: null,
  keySaved: true,
  keyCheck: null,
  claudeModels: [
    { id: "claude-haiku-5-5", label: "Haiku 5.5", note: "" },
    { id: "claude-sonnet-5-6", label: "Sonnet 5.6", note: "" },
  ],
  budgetBounds: { min: 0.05, max: 20, default: 1 },
  monthlyLimitBounds: { min: 1, max: 500, default: 10 },
};

test("the summary names both Claude models, the Task budget and the monthly limit", () => {
  expect(modelSummary(model)).toBe("Tasks run on Claude Haiku 5.5, or Sonnet 5.6 for harder requests, up to $1 a Task and $10 a month.");
});

test("this month's spend is in dollars and cents, of the limit", () => {
  expect(monthSpend(model)).toBe("This month: $3.27 of $10");
  expect(monthSpend({ ...model, monthSpentUsd: 0, monthlyLimitUsd: 25.5 })).toBe("This month: $0.00 of $25.50");
});
