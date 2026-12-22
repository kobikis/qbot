/** What qbot remembers of one past Task, as /api/memory sends it (qbot.memory.routes). */
export interface MemoryEntry {
  readonly id: string;
  readonly taskId: string;
  /** When the Task started (UTC ISO). */
  readonly at: string;
  readonly request: string;
  /** A short summary of its answer, or why it failed. */
  readonly content: string;
  readonly failed: boolean;
  /** The Task read external content (mail, a web page, the agent's List items). */
  readonly external: boolean;
  /** The Task read the Owner's private data. */
  readonly private: boolean;
  /** The names of the files sent with it: memory keeps names only. */
  readonly attachments: readonly string[];
  /** Where it came from, in words: "From a chat", "From schedule #3". */
  readonly source: string;
  /** The Conversation it was asked in. */
  readonly chat: string | null;
}

export interface MemoryPage {
  readonly entries: readonly MemoryEntry[];
  readonly total: number;
  readonly paused: boolean;
}

/** The most entries a page may hold, and how many it holds unless the Owner shows more. */
export const MEMORY_PAGE_LIMIT = 100;
export const MEMORY_PAGE_SIZE = 20;

/** The mark on a memory made while its Task read external content. */
export const MEMORY_EXTERNAL_LABEL = "from external content";

/** What the Owner types to confirm Forget everything. */
export const FORGET_EVERYTHING_WORD = "forget";

/** What a memory is about: the Owner's request, else the files sent with it. */
export function memoryTitle(entry: MemoryEntry): string {
  return entry.request.trim() || entry.attachments.join(", ") || "A Task";
}

function memories(count: number): string {
  return count === 1 ? "1 memory" : `${count} memories`;
}

/** One line about a page of memory: how many there are, how many it shows, and whether memory is paused. */
export function memoryPageSummary(page: MemoryPage, search = ""): string {
  const words = search.trim();
  const shown = page.entries.length;
  let line: string;
  if (page.total === 0) line = words ? `Nothing it remembers matches “${words}”.` : "qbot remembers nothing yet.";
  else if (shown < page.total) line = `Showing the newest ${shown} of ${memories(page.total)}${words ? ` matching “${words}”` : ""}.`;
  else line = words ? `${memories(page.total)} ${page.total === 1 ? "matches" : "match"} “${words}”.` : `${memories(page.total)}.`;
  return page.paused ? `${line} Memory is paused: nothing new is remembered.` : line;
}

/** The toast after Forget everything: the memories, and the Reply examples when there were any. */
export function forgottenWords(memories: number, replyExamples: number): string {
  const forgot = memories === 1 ? "Forgot 1 memory" : `Forgot ${memories} memories`;
  if (replyExamples === 0) return forgot;
  return `${forgot} and ${replyExamples === 1 ? "1 Reply example" : `${replyExamples} Reply examples`}`;
}
