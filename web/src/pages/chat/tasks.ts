import type { Chart } from "@/lib/chart";
import type { Proposal } from "@/pages/inbox/proposals";

/** A Task as the API sends it (qbot.tasks.service.TaskView). Steps and Plan items are what the
 * agent reported, already checked and capped by the app: show them as plain text. */

/**
 * "queued": it waits, for qbot's agent while it is down or restarting, or for the Task before it
 * in its Conversation (then its startedAt is when it was sent); `notice` says which.
 * "waiting": paused until the Owner decides its Proposals in the Inbox, or answers its `question`.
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

/** What the gateway counted for a Task's model calls: on Claude, an estimate in dollars. */
export interface TaskCost {
  readonly usd: number;
  readonly inputTokens: number;
  readonly outputTokens: number;
  readonly cacheWriteTokens: number;
  readonly cacheReadTokens: number;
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
  /** What it ran on ("Sonnet 5.6", "qwen3:8b on Ollama"), once it started. */
  readonly model?: string | null;
  /** What its model calls cost, once it ended; null if nothing was counted. */
  readonly cost?: TaskCost | null;
  /** qbot wrote the answer itself, with no model (a Watch's notice): show it as plain text, never Markdown. */
  readonly plain?: boolean;
  /** Charts qbot draws under the answer, from the numbers the Task handed over (qbot#84). */
  readonly charts?: readonly Chart[];
  /** While it waits on a Question (qbot#116): what it asks. The next message here answers it. */
  readonly question?: Proposal | null;
}

/** qbot's own answer to a chat command (qbot.chat_commands): no Task was started. */
export interface CommandReply {
  readonly reply: string;
  /** The page that shows what the command did, e.g. "/schedules". */
  readonly open: string | null;
  /** What else to say of it: the message's files weren't used, say. */
  readonly notice?: string | null;
}

export function isCommandReply(sent: Task | CommandReply): sent is CommandReply {
  return "reply" in sent;
}
