import { describe, expect, test } from "vitest";
import { durationText, inProgress, planCount, statusLine, stepsSummary } from "./progress";
import type { Task } from "./tasks";

const working: Task = {
  id: "t1",
  conversationId: "c1",
  text: "Plan my day",
  status: "working",
  notice: null,
  startedAt: "2026-12-18T10:00:00+00:00",
  endedAt: null,
  answer: null,
  failure: null,
  steps: [],
  stepCount: 0,
  plan: [],
  lines: [],
};
const at = (iso: string) => Date.parse(iso);

describe("a Task's status line", () => {
  test("says how long it has worked and what it is doing, with the Plan's count", () => {
    expect(statusLine(working, at("2026-12-18T10:00:30Z"))).toBe("Working (30s)");
    const stepped = { ...working, steps: [{ at: "2026-12-18T10:01:00+00:00", text: "Searching your notes" }], stepCount: 1 };
    expect(statusLine(stepped, at("2026-12-18T10:01:20Z"))).toBe("Working (1m 20s): Searching your notes");
    const planned: Task = {
      ...stepped,
      plan: [
        { text: "Read the inbox", status: "completed" },
        { text: "Check the calendar", status: "completed" },
        { text: "Write it up", status: "in_progress" },
      ],
    };
    expect(statusLine(planned, at("2026-12-18T10:01:20Z"))).toBe("Working (1m 20s): Searching your notes · 2 of 3 done");
    expect(planCount(working)).toBeUndefined();
  });

  test("sends the Owner to the Inbox while it waits for an approval", () => {
    expect(statusLine({ ...working, status: "waiting" }, at("2026-12-18T11:00:00Z"))).toBe("Waiting for your approval in the Inbox");
  });

  test("asks for an answer while a Question of it waits", () => {
    const question = { title: "Which hotel?" } as Task["question"];
    expect(statusLine({ ...working, status: "waiting", question }, at("2026-12-18T11:00:00Z"))).toBe("Waiting for your answer");
  });

  test("says how long it took once it ended", () => {
    expect(statusLine({ ...working, status: "done", endedAt: "2026-12-18T10:02:05+00:00" }, at("2026-12-18T11:00:00Z"))).toBe("Done in 2m 05s");
    expect(statusLine({ ...working, status: "failed", endedAt: "2026-12-18T10:00:07+00:00" }, at("2026-12-18T11:00:00Z"))).toBe("Failed after 7s");
  });

  test("says how long it has waited while the agent is down", () => {
    const queued: Task = { ...working, status: "queued", notice: "qbot's agent is restarting; I'll answer as soon as it's back." };
    expect(statusLine(queued, at("2026-12-18T10:00:42Z"))).toBe("Waiting (42s)");
    expect(inProgress(queued)).toBe(true);
    expect(inProgress(working)).toBe(true);
    expect(inProgress({ ...working, status: "done" })).toBe(false);
  });

  test("folds the steps into one line when it ends", () => {
    const ended: Task = { ...working, status: "done", endedAt: "2026-12-18T10:02:05+00:00", stepCount: 12 };
    expect(stepsSummary(ended)).toBe("12 steps, 2m 05s");
    expect(stepsSummary({ ...ended, stepCount: 1 })).toBe("1 step, 2m 05s");
  });

  test("writes durations as seconds, minutes and hours", () => {
    expect(durationText(0)).toBe("0s");
    expect(durationText(59_400)).toBe("59s");
    expect(durationText(60_000)).toBe("1m 00s");
    expect(durationText(3_725_000)).toBe("1h 02m");
  });
});
