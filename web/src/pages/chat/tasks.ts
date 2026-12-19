/** A Task as the API sends it (qbot.tasks.service.TaskView). Steps and Plan items are what the
 * agent reported, already checked and capped by the app: show them as plain text. */

export type TaskStatus = "working" | "done" | "failed";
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
  /** What it ran on ("Sonnet 5.5", "qwen3:8b on Ollama"), once it started. */
  readonly model?: string | null;
  /** What its model calls cost, once it ended; null if nothing was counted. */
  readonly cost?: TaskCost | null;
}
