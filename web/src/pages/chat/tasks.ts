/** A Task as the API sends it (qbot.tasks.service.TaskView). Steps and Plan items are what the
 * agent reported, already checked and capped by the app: show them as plain text. */

/**
 * "queued": it waits, for qbot's agent while it is down or restarting, or for the Task before it
 * in its Conversation (then its startedAt is when it was sent); `notice` says which.
 * "waiting": paused until the Owner decides its Proposals in the Inbox.
 */
export type TaskStatus = "queued" | "working" | "waiting" | "done" | "failed";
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
  readonly notice: string | null;
  readonly startedAt: string;
  readonly endedAt: string | null;
  readonly answer: string | null;
  readonly failure: string | null;
  readonly steps: readonly TaskStep[];
  readonly stepCount: number;
  readonly plan: readonly PlanItem[];
  readonly lines: readonly string[];
}

/** qbot's own answer to a chat command (qbot.chat_commands): no Task was started. */
export interface CommandReply {
  readonly reply: string;
  /** The page that shows what the command did, e.g. "/schedules". */
  readonly open: string | null;
}

export function isCommandReply(sent: Task | CommandReply): sent is CommandReply {
  return "reply" in sent;
}
