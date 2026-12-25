import { expect, test } from "vitest";
import { conversationPath, pickerChoices } from "./model-picker";

const claudeModels = [
  { id: "claude-haiku-5-5", label: "Haiku 5.5" },
  { id: "claude-sonnet-5-6", label: "Sonnet 5.6" },
  { id: "claude-opus-5-5", label: "Opus 5.5" },
];

test("on Claude, the picker offers Auto, then each model by label", () => {
  expect(pickerChoices({ provider: "anthropic", claudeModels }).map((choice) => choice.label)).toEqual(["Auto", "Haiku 5.5", "Sonnet 5.6", "Opus 5.5"]);
  expect(pickerChoices({ provider: "anthropic", claudeModels })[0]).toEqual({ value: "auto", label: "Auto" });
});

test("on Ollama, or before the settings load, there is nothing to pick", () => {
  expect(pickerChoices({ provider: "ollama", claudeModels })).toEqual([]);
  expect(pickerChoices(undefined)).toEqual([]);
});

test("a Conversation's choice is asked for by its id", () => {
  expect(conversationPath("a&b")).toBe("/api/conversations/a%26b");
});
