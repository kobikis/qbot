import type { Task } from "./tasks";

/** The Chat page's Conversations: the open one is `?chat=<id>` in the address; none open is a
 * new chat, whose first message starts a Conversation. */

/** One Conversation as "Past conversations" lists it (qbot.conversations.routes). Its title is
 * its first message, on one line, cut short. */
export interface ConversationSummary {
  readonly id: string;
  readonly title: string;
  readonly startedAt: string;
  readonly activeAt: string;
  readonly taskCount: number;
}

export interface Conversations {
  readonly count: number;
  /** The latest active first, at most 100. */
  readonly conversations: readonly ConversationSummary[];
}

/** Where a Conversation opens in the Chat page; without one (a Task from before Conversations),
 * a new chat. */
export function chatHref(conversationId: string | null): string {
  return conversationId === null ? "/chat" : `/chat?chat=${encodeURIComponent(conversationId)}`;
}

/** The API path of the open Conversation's Tasks. */
export function tasksPath(open: string): string {
  return `/api/tasks?conversation=${encodeURIComponent(open)}`;
}

/** The open Conversation's Tasks once its list arrives. A Task sent while the list was on its way
 * isn't in it: it stays shown, after the listed ones. */
export function withSentSince(listed: readonly Task[], shown: readonly Task[] | undefined): readonly Task[] {
  const ids = new Set(listed.map((task) => task.id));
  return [...listed, ...(shown ?? []).filter((task) => !ids.has(task.id))];
}

/** "3 Tasks · 19 Dec": how much is in a Conversation, and when the Owner last wrote in it. */
export function conversationDetail(conversation: ConversationSummary): string {
  const count = `${conversation.taskCount} ${conversation.taskCount === 1 ? "Task" : "Tasks"}`;
  const day = new Date(conversation.activeAt).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  return `${count} · ${day}`;
}
