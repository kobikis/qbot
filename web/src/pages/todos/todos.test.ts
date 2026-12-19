import { describe, expect, it } from "vitest";
import { origin, type Todo } from "./todos";

const todo: Todo = {
  id: "1",
  number: 1,
  text: "Pay rent",
  due: null,
  dueText: null,
  source: "owner",
  surface: "slack",
  taskId: null,
  taskText: null,
  status: "open",
  createdAt: "2026-12-19T09:00:00+00:00",
  snoozedUntil: null,
  doneAt: null,
};

describe("where a to-do came from", () => {
  it("names the Surface the Owner added it on", () => {
    expect(origin(todo)).toBe("added via Slack");
    expect(origin({ ...todo, surface: "web" })).toBe("added via the web");
  });

  it("names the Task qbot added it in, shortened", () => {
    expect(origin({ ...todo, source: "qbot", surface: null, taskId: "t", taskText: "What's   on today?" })).toBe("from qbot: “What's on today?”");
    expect(origin({ ...todo, source: "qbot", surface: null, taskId: "t", taskText: "x".repeat(80) })).toBe(`from qbot: “${"x".repeat(59)}…”`);
    expect(origin({ ...todo, source: "qbot", surface: null })).toBe("from qbot");
  });
});
