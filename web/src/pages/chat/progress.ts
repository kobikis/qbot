import type { Task } from "./tasks";

/**
 * A Task's progress in words, ported from software-factory #265 (assistant-task-progress.ts):
 * "Working (1m 20s): Updating its Plan · 2 of 5 done" while it works, "Waiting (12s)" while it
 * waits for qbot's agent (qbot#6), "Waiting for your approval in the Inbox" while a Proposal of
 * it waits (qbot#8), "Waiting for your answer" while a Question of it does (qbot#116), "Done in 2m 05s" or "Failed after 7s" once it ends, and its steps folded
 * into "12 steps, 2m 05s".
 */

/** A duration as people say it: "45s", "2m 05s", "1h 02m". */
export function durationText(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${String(seconds % 60).padStart(2, "0")}s`;
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;
}

/** How long the Task worked: until it ended, or until `now`. */
function worked(task: Task, now: number): string {
  return durationText((task.endedAt === null ? now : Date.parse(task.endedAt)) - Date.parse(task.startedAt));
}

/** "2 of 5 done": how far the Plan is, or undefined without one. */
export function planCount(task: Task): string | undefined {
  if (task.plan.length === 0) return undefined;
  return `${task.plan.filter((item) => item.status === "completed").length} of ${task.plan.length} done`;
}

/** Whether the Task hasn't ended: it works, or waits for qbot's agent. */
export function inProgress(task: Task): boolean {
  return task.status === "working" || task.status === "queued";
}

/** The Task's status in one line. */
export function statusLine(task: Task, now: number): string {
  if (task.status === "done") return `Done in ${worked(task, now)}`;
  if (task.status === "failed") return `Failed after ${worked(task, now)}`;
  if (task.status === "queued") return `Waiting (${worked(task, now)})`;
  if (task.status === "waiting") return task.question != null ? "Waiting for your answer" : "Waiting for your approval in the Inbox";
  const latest = task.steps.at(-1)?.text;
  const count = planCount(task);
  return `Working (${worked(task, now)})${latest === undefined ? "" : `: ${latest}`}${count === undefined ? "" : ` · ${count}`}`;
}

/** A Task's steps folded into one line once it ended: "12 steps, 2m 05s". */
export function stepsSummary(task: Task): string {
  const count = task.stepCount;
  return `${count} ${count === 1 ? "step" : "steps"}, ${worked(task, Date.parse(task.endedAt ?? task.startedAt))}`;
}
