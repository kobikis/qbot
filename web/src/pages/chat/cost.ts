import type { Task, TaskCost } from "./tasks";

/**
 * What a Task ran on and what it cost, in one line under its answer: "Sonnet 5.6 · $0.06 · 25.0k
 * tokens", "qwen3:8b on Ollama · free · 300 tokens". The cost is the gateway's estimate from the
 * tokens Claude reported (software-factory's usd and tokenCount).
 */

/** "$1.23"; a cost below a cent is "under $0.01", never "$0.00". */
export function usd(amount: number): string {
  if (amount > 0 && amount < 0.005) return "under $0.01";
  return `$${amount.toFixed(2)}`;
}

function tokens(cost: TaskCost): string {
  const total = cost.inputTokens + cost.outputTokens + cost.cacheWriteTokens + cost.cacheReadTokens;
  const short = total >= 1_000_000 ? `${(total / 1_000_000).toFixed(1)}M` : total >= 1000 ? `${(total / 1000).toFixed(1)}k` : String(total);
  return `${short} tokens`;
}

export function costLine(task: Pick<Task, "model" | "cost">): string | undefined {
  if (task.model === undefined || task.model === null) return undefined;
  const cost = task.cost;
  if (cost === undefined || cost === null) return task.model;
  return `${task.model} · ${cost.usd === 0 ? "free" : usd(cost.usd)} · ${tokens(cost)}`;
}

/** The tokens, kind by kind, for a tooltip. */
export function costBreakdown(cost: TaskCost): string {
  return `Estimated cost; input ${cost.inputTokens}, output ${cost.outputTokens}, cache write ${cost.cacheWriteTokens}, cache read ${cost.cacheReadTokens}`;
}
