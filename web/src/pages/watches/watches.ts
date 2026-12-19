/**
 * A watch as the API sends it (qbot.watches.service.WatchView): where it looks, what it does and
 * where it stands, in the app's words. Its last firing's title is someone's mail subject,
 * notification or event title: untrusted, and only ever shown as plain text.
 */
export interface Watch {
  readonly number: number;
  readonly name: string;
  readonly status: "waiting" | "active" | "paused";
  readonly statusText: string;
  readonly sourceText: string;
  readonly thenText: string;
  readonly madeIn: "web" | "slack" | "telegram";
  readonly createdAt: string;
  readonly lastCheckedAt: string | null;
  readonly lastFired: { readonly at: string; readonly title: string; readonly taskId: string; readonly conversationId: string | null } | null;
  readonly lastError: { readonly at: string; readonly reason: string } | null;
  /** Its check fails now, or it paused itself. */
  readonly failing: boolean;
  /** The Inbox Proposal waiting for your approval. */
  readonly proposalId: string | null;
}

export interface WatchList {
  readonly watches: readonly Watch[];
}

const MADE_IN: Readonly<Record<Watch["madeIn"], string>> = { web: "the chat", slack: "Slack", telegram: "Telegram" };

/** "asked for in Slack": where the watch was asked for, which is where its firings answer. */
export function madeInText(watch: Pick<Watch, "madeIn">): string {
  return `asked for in ${MADE_IN[watch.madeIn]}`;
}

/** "3 watches · 1 waiting for approval", or "No watches". */
export function watchesSummary(watches: readonly Watch[]): string {
  if (watches.length === 0) return "No watches";
  const count = `${watches.length} ${watches.length === 1 ? "watch" : "watches"}`;
  const waiting = watches.filter((watch) => watch.status === "waiting").length;
  return waiting === 0 ? count : `${count} · ${waiting} waiting for approval`;
}
