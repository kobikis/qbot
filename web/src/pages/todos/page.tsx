import { CircleAlert, ListTodo } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Page } from "@/components/shell/page";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { textDirection } from "@/lib/text-direction";
import { origin, TODO_TEXT_LIMIT, type Todo, type TodoChange, type TodoList } from "./todos";

/**
 * The To-dos page: the Owner's open to-dos (overdue first), those snoozed, and those done in the
 * last 7 days, each with Done, Snooze and Delete, and a form to add one. A to-do's words may come
 * from mail through qbot, so they show as plain text, never as links.
 */
export default function TodosPage() {
  const [list, setList] = useState<TodoList>();
  const [loadError, setLoadError] = useState<string>();
  const load = useCallback(async () => {
    try {
      setList(await api<TodoList>("/api/todos"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);
  useEffect(() => void load(), [load]);

  const total = list === undefined ? undefined : list.open.length;
  return (
    <Page title="To-dos" summary={total === undefined ? undefined : `${total} open`}>
      <section aria-label="To-dos" className="flex max-w-3xl flex-col gap-5">
        <p className="m-0 text-sm text-muted-foreground">
          Add one here, or send <code className="font-mono text-xs text-foreground">todo</code> and what to do in the chat, Slack or Telegram, with a day at the
          end if it&apos;s due (<code className="font-mono text-xs text-foreground">todo call the bank friday</code>). qbot adds the action items it finds.
        </p>
        <NewTodoForm onAdded={load} />
        {loadError !== undefined && (
          <p role="alert" className="m-0 text-sm text-failed">
            Couldn&apos;t load the to-dos: {loadError}
          </p>
        )}
        {list !== undefined && (
          <>
            <TodoGroup heading="Open" label="Open to-dos" empty="Nothing open." todos={list.open} onChanged={load} />
            {list.snoozed.length > 0 && <TodoGroup heading="Snoozed" label="Snoozed to-dos" todos={list.snoozed} onChanged={load} />}
            {list.done.length > 0 && <TodoGroup heading="Done in the last 7 days" label="Done to-dos" todos={list.done} onChanged={load} />}
          </>
        )}
      </section>
    </Page>
  );
}

function TodoGroup({
  heading,
  label,
  empty,
  todos,
  onChanged,
}: {
  heading: string;
  label: string;
  empty?: string;
  todos: readonly Todo[];
  onChanged: () => Promise<void>;
}) {
  return (
    <div className="flex flex-col gap-2">
      <h2 className="m-0 text-sm font-semibold">
        {heading} <span className="font-normal text-muted-foreground">({todos.length})</span>
      </h2>
      {todos.length === 0 ? (
        <p className="m-0 text-sm text-muted-foreground">{empty}</p>
      ) : (
        <ul aria-label={label} className="m-0 flex list-none flex-col gap-2 p-0">
          {todos.map((todo) => (
            <TodoRow key={todo.id} todo={todo} onChanged={onChanged} />
          ))}
        </ul>
      )}
    </div>
  );
}

function TodoRow({ todo, onChanged }: { todo: Todo; onChanged: () => Promise<void> }) {
  const id = encodeURIComponent(todo.id);
  async function act(path: string, method: "POST" | "DELETE", failed: string) {
    try {
      await api<unknown>(path, { method });
    } catch (caught) {
      showToast({ kind: "error", title: failed, description: problem(caught) });
    }
    await onChanged();
  }
  const change = (what: TodoChange) => act(`/api/todos/${id}/${what}`, "POST", "Couldn't change the to-do");
  const open = todo.status === "open";
  const snoozed = open && todo.snoozedUntil !== null;
  const overdue = open && todo.dueText?.startsWith("was due") === true;

  return (
    <li className="flex flex-col gap-1.5 rounded-xl border border-border-subtle bg-card px-3.5 py-3 text-sm">
      <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <ListTodo aria-hidden className="size-3.5 text-primary" />
        <strong className="font-semibold text-foreground">#{todo.number}</strong>
        {todo.dueText !== null && <span className={overdue ? "text-failed" : undefined}>· {todo.dueText}</span>}
        {snoozed && <span>· snoozed until {todo.snoozedUntil}</span>}
        {todo.doneAt !== null && <span>· done {new Date(todo.doneAt).toLocaleDateString()}</span>}
        <span>· {origin(todo)}</span>
      </span>
      <p dir={textDirection(todo.text)} className={`m-0 leading-relaxed break-words whitespace-pre-wrap ${open ? "" : "text-muted-foreground line-through"}`}>{todo.text}</p>
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {open && (
          <Button size="xs" variant="outline" onClick={() => void change("done")}>
            Done
          </Button>
        )}
        {open && !snoozed && (
          <>
            <Button size="xs" variant="ghost" aria-label="Snooze until tomorrow" onClick={() => void change("snooze-tomorrow")}>
              Tomorrow
            </Button>
            <Button size="xs" variant="ghost" aria-label="Snooze until next week" onClick={() => void change("snooze-next-week")}>
              Next week
            </Button>
          </>
        )}
        <Button size="xs" variant="ghost" onClick={() => void act(`/api/todos/${id}`, "DELETE", "Couldn't delete the to-do")}>
          Delete
        </Button>
      </div>
    </li>
  );
}

function NewTodoForm({ onAdded }: { onAdded: () => Promise<void> }) {
  const [text, setText] = useState("");
  const [due, setDue] = useState("");
  const [error, setError] = useState<string>();
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending) return;
    setSending(true);
    setError(undefined);
    try {
      await api<Todo>("/api/todos", { body: { text, ...(due !== "" && { due }) } });
      setText("");
      setDue("");
      await onAdded();
    } catch (caught) {
      setError(problem(caught));
    } finally {
      setSending(false);
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)} aria-label="New to-do" className="flex flex-col gap-2.5 rounded-xl border border-border-subtle bg-card px-3.5 py-3">
      <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto]">
        <Label>
          To-do
          <Input value={text} onChange={(event) => setText(event.target.value)} maxLength={TODO_TEXT_LIMIT} placeholder="Book the dentist" />
        </Label>
        <Label>
          Due
          <Input type="date" value={due} onChange={(event) => setDue(event.target.value)} />
        </Label>
      </div>
      {error !== undefined && (
        <p role="alert" className="m-0 flex items-center gap-1.5 text-sm text-failed">
          <CircleAlert aria-hidden className="size-4 shrink-0" />
          {error}
        </p>
      )}
      <div>
        <Button type="submit" size="sm" disabled={sending}>
          Add to-do
        </Button>
      </div>
    </form>
  );
}
