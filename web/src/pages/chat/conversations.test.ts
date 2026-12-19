import { expect, test } from "vitest";
import { conversationDetail, tasksPath } from "./conversations";

const conversation = { id: "c1", title: "Plan my day", startedAt: "2026-12-18T10:00:00+00:00", activeAt: "2026-12-19T10:00:00+00:00", taskCount: 3 };

test("a Conversation's Tasks are asked for by its id", () => {
  expect(tasksPath("ab12")).toBe("/api/tasks?conversation=ab12");
  expect(tasksPath("a&b")).toBe("/api/tasks?conversation=a%26b");
});

test("a listed Conversation says how many Tasks it has", () => {
  expect(conversationDetail(conversation)).toMatch(/^3 Tasks · /);
  expect(conversationDetail({ ...conversation, taskCount: 1 })).toMatch(/^1 Task · /);
});
