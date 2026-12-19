/** A Task as the API sends it (qbot.tasks.service.TaskView). A "queued" one waits for the Task
 * before it in its Conversation; its startedAt is when it was sent. Steps and Plan items are what the
 * agent reported, already checked and capped by the app: show them as plain text. */

export type TaskStatus = "queued" | "working" | "done" | "failed";
export type PlanStatus = "pending" | "in_progress" | "completed";

export interface TaskStep {
  readonly at: string;
  readonly text: string;
}

export interface PlanItem {
  readonly text: string;
  readonly status: PlanStatus;
}

export interface Task {
  readonly id: string;
  /** The Conversation it belongs to; null only for a Task from before Conversations. */
  readonly conversationId: string | null;
  readonly text: string;
  readonly status: TaskStatus;
  readonly startedAt: string;
  readonly endedAt: string | null;
  readonly answer: string | null;
  readonly failure: string | null;
  readonly steps: readonly TaskStep[];
  readonly stepCount: number;
  readonly plan: readonly PlanItem[];
  readonly lines: readonly string[];
}
