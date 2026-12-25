import { expect, test } from "vitest";
import { chatHref, conversationDetail, tasksPath, withSentSince } from "./conversations";
import type { Task } from "./tasks";

const conversation = { id: "c1", title: "Plan my day", startedAt: "2026-12-18T10:00:00+00:00", activeAt: "2026-12-19T10:00:00+00:00", taskCount: 3 };

test("a Conversation's Tasks are asked for by its id", () => {
  expect(tasksPath("ab12")).toBe("/api/tasks?conversation=ab12");
  expect(tasksPath("a&b")).toBe("/api/tasks?conversation=a%26b");
});

test("a listed Conversation says how many Tasks it has", () => {
  expect(conversationDetail(conversation)).toMatch(/^3 Tasks · /);
  expect(conversationDetail({ ...conversation, taskCount: 1 })).toMatch(/^1 Task · /);
});

test("a Conversation opens at /chat?chat=<id>; without one, a new chat", () => {
  expect(chatHref("ab12")).toBe("/chat?chat=ab12");
  expect(chatHref(null)).toBe("/chat");
});

test("a Task sent while the Conversation's list was loading stays shown", () => {
  const task = (id: string, status: Task["status"]) => ({ id, status }) as Task;
  const listed = [task("first", "working")];
  expect(withSentSince(listed, [task("first", "queued"), task("follow-up", "queued")])).toEqual([task("first", "working"), task("follow-up", "queued")]);
  expect(withSentSince(listed, undefined)).toEqual(listed);
});
