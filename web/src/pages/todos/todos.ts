/** A to-do as the API sends it (qbot.todos.store.TodoView). Its text may come from mail through
 * qbot: show it as plain text, never as links or Markdown. */
export interface Todo {
  readonly id: string;
  readonly number: number;
  readonly text: string;
  readonly due: string | null;
  /** "due today", "due 2026-12-25", "was due 2026-12-01". */
  readonly dueText: string | null;
  readonly source: "owner" | "qbot";
  readonly surface: "web" | "slack" | "telegram" | null;
  readonly taskId: string | null;
  readonly taskText: string | null;
  readonly status: "open" | "done";
  readonly createdAt: string;
  readonly snoozedUntil: string | null;
  readonly doneAt: string | null;
}

/** The To-dos page: grouped and ordered by the app, in the Owner's time zone. */
export interface TodoList {
  readonly today: string;
  readonly open: readonly Todo[];
  readonly snoozed: readonly Todo[];
  readonly done: readonly Todo[];
}

export type TodoChange = "done" | "snooze-tomorrow" | "snooze-next-week";

/** The longest a to-do may be, in characters (qbot.todos.store.TEXT_LIMIT). */
export const TODO_TEXT_LIMIT = 200;

const SURFACE_NAMES = { web: "the web", slack: "Slack", telegram: "Telegram" } as const;

/** Where a to-do came from, in words: "added via Slack", "from qbot: “What's on today?”". */
export function origin(todo: Todo): string {
  if (todo.source === "owner") return `added via ${SURFACE_NAMES[todo.surface ?? "web"]}`;
  return todo.taskText === null ? "from qbot" : `from qbot: “${shortened(todo.taskText)}”`;
}

/** A Task's request, short enough to name it beside a to-do. */
export function shortened(text: string): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length > 60 ? `${line.slice(0, 59)}…` : line;
}
