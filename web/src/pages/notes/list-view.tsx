import { ArrowDown, ArrowUp, X } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { textDirection } from "@/lib/text-direction";
import { LIST_NAME_MAX, changeList, createList, deleteNote, isEntry, isPlainItem, listCounts, type List, type ListChange, type ListItem, type ListPlainItem } from "./notes";

// A List on the Notes page (qbot#10, ported from software-factory #273): its plain items as
// checkboxes, ticked ones under "Done (n)" with Clear done, its entries as a Key/Value table edited
// in place, an Add item box read as chat reads it, moving items up and down, and Delete….
// Every word in a List may come from mail through qbot: it is shown as plain text, never Markdown.

/** The form for a new List: its name, and Create list. */
export function NewListForm({ onCreated, onCancel }: { onCreated: (list: List) => void; onCancel: () => void }) {
  const [title, setTitle] = useState("");
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const nameInput = useRef<HTMLInputElement>(null);
  useEffect(() => nameInput.current?.focus(), []);

  async function create(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    try {
      onCreated(await createList(title));
    } catch (caught) {
      setError(problem(caught));
      setSaving(false);
    }
  }

  return (
    <form aria-label="New list" onSubmit={create} className="flex min-w-0 flex-col gap-4 rounded-xl border border-border-subtle bg-card px-4 py-3">
      <Label className="flex flex-col items-stretch gap-1.5">
        Name
        <Input ref={nameInput} value={title} onChange={(event) => setTitle(event.target.value)} maxLength={LIST_NAME_MAX} required placeholder="groceries, packing, phones…" />
      </Label>
      {error !== undefined && (
        <p role="alert" className="m-0 text-sm text-failed">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" disabled={saving}>
          {saving ? "Creating…" : "Create list"}
        </Button>
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/** One List, changed in place: each change is saved at once and the List redrawn as qbot keeps it. `confirmDelete`: open with its Delete / Keep question (from `list delete` in the chat). */
export function ListView({ list: initial, focus, confirmDelete, onChanged, onDeleted }: { list: List; focus: boolean; confirmDelete: boolean; onChanged: () => void; onDeleted: () => void }) {
  const [list, setList] = useState(initial);
  const [error, setError] = useState<string>();
  const [adding, setAdding] = useState("");
  const [confirming, setConfirming] = useState<boolean | undefined>(confirmDelete || undefined); // false after Keep, which puts focus back on Delete…
  const [busy, setBusy] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const deleteButton = useRef<HTMLButtonElement>(null);
  const confirmation = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (focus && !confirmDelete) heading.current?.focus();
  }, [focus, confirmDelete]);
  useEffect(() => {
    if (confirming) confirmation.current?.focus();
    else if (confirming === false) deleteButton.current?.focus();
  }, [confirming]);

  async function change(next: ListChange): Promise<boolean> {
    setBusy(true);
    try {
      setList(await changeList(list.id, next));
      setError(undefined);
      onChanged();
      return true;
    } catch (caught) {
      setError(problem(caught));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function add(event: FormEvent) {
    event.preventDefault();
    if (adding.trim() === "") return;
    // Typed as in chat: commas or new lines between items, `key: value` for an entry.
    if (await change({ type: "add", items: adding })) setAdding("");
  }

  async function remove() {
    setBusy(true);
    try {
      await deleteNote(list.id);
      showToast({ kind: "success", title: `Deleted ${list.title}.` });
      onDeleted();
    } catch (caught) {
      setBusy(false);
      setError(problem(caught));
    }
  }

  function keep() {
    setConfirming(false);
    showToast({ kind: "info", title: `Kept ${list.title}.` });
  }

  const entries = list.items.filter(isEntry);
  const plain = list.items.filter(isPlainItem);
  const open = plain.filter((item) => !item.done);
  const done = plain.filter((item) => item.done);
  const count = list.items.length;
  /** Moves an item one place up or down among those shown with it, to its neighbour's place in the whole List. */
  const move = (group: readonly ListItem[], item: ListItem, by: -1 | 1) => {
    const neighbour = group[group.indexOf(item) + by];
    if (neighbour !== undefined) void change({ type: "move", itemId: item.id, to: list.items.indexOf(neighbour) });
  };
  const label = (item: ListItem) => (isEntry(item) ? item.key : item.text);
  const controls = (group: readonly ListItem[], item: ListItem) => (
    <span className="flex shrink-0 items-center">
      <Button type="button" size="icon" variant="ghost" aria-label={`Move ${label(item)} up`} disabled={busy || group.indexOf(item) === 0} onClick={() => move(group, item, -1)}>
        <ArrowUp aria-hidden className="size-4" />
      </Button>
      <Button type="button" size="icon" variant="ghost" aria-label={`Move ${label(item)} down`} disabled={busy || group.indexOf(item) === group.length - 1} onClick={() => move(group, item, 1)}>
        <ArrowDown aria-hidden className="size-4" />
      </Button>
      <Button type="button" size="icon" variant="ghost" aria-label={`Remove ${label(item)}`} disabled={busy} onClick={() => void change({ type: "remove", itemId: item.id })}>
        <X aria-hidden className="size-4" />
      </Button>
    </span>
  );
  // One side for the whole List, so a Hebrew one with an English item doesn't zigzag.
  const direction = textDirection([...open, ...done].map((item) => item.text).join(" "));
  const checkbox = (group: readonly ListItem[], item: ListPlainItem) => (
    <li key={item.id} className="flex items-center gap-2">
      <label className="flex min-w-0 flex-1 items-center gap-2 text-sm">
        <input type="checkbox" checked={item.done} disabled={busy} onChange={() => void change({ type: "toggle", itemId: item.id })} className="size-4 shrink-0 accent-primary" />
        <span className={item.done ? "break-words text-muted-foreground line-through" : "break-words"}>{item.text}</span>
        {item.addedByQbot && <span className="shrink-0 text-xs text-muted-foreground">added by qbot</span>}
      </label>
      {controls(group, item)}
    </li>
  );

  return (
    <article aria-label={list.title} className="flex min-w-0 flex-col gap-4 rounded-xl border border-border-subtle bg-card px-4 py-3">
      <div className="flex flex-col gap-0.5">
        <h2 ref={heading} tabIndex={-1} dir={textDirection(list.title)} className="m-0 text-lg font-semibold outline-none">
          {list.title}
        </h2>
        <p className="m-0 text-xs text-muted-foreground">List · {listCounts(list.items)}</p>
      </div>
      {entries.length > 0 && (
        <table aria-label="Entries" className="w-full border-collapse text-sm">
          <thead>
            <tr className="text-left text-xs text-muted-foreground">
              <th scope="col" className="w-1/3 py-1 font-medium">
                Key
              </th>
              <th scope="col" className="py-1 font-medium">
                Value
              </th>
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => (
              <tr key={`${entry.id}:${entry.key}:${entry.value}`}>
                <td className="py-1 pr-2">
                  <EntryField label={`Key of ${entry.key}`} value={entry.key} disabled={busy} onSave={(key) => change({ type: "edit", itemId: entry.id, key })} />
                </td>
                <td className="py-1 pr-2">
                  <EntryField label={`Value of ${entry.key}`} value={entry.value} disabled={busy} onSave={(value) => change({ type: "edit", itemId: entry.id, value })} />
                </td>
                <td className="py-1">{controls(entries, entry)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open.length > 0 && (
        <ul aria-label="Items" dir={direction} className="m-0 flex list-none flex-col gap-1 p-0">
          {open.map((item) => checkbox(open, item))}
        </ul>
      )}
      {done.length > 0 && (
        <section aria-labelledby={`done-${list.id}`} className="flex flex-col gap-1">
          <div className="flex items-center justify-between gap-2">
            <h3 id={`done-${list.id}`} className="m-0 text-sm font-medium text-muted-foreground">
              Done ({done.length})
            </h3>
            <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => void change({ type: "clear" })}>
              Clear done
            </Button>
          </div>
          <ul aria-label="Done items" dir={direction} className="m-0 flex list-none flex-col gap-1 p-0">
            {done.map((item) => checkbox(done, item))}
          </ul>
        </section>
      )}
      {count === 0 && <p className="m-0 text-sm text-muted-foreground">Nothing on it yet.</p>}
      <form aria-label="Add to the list" onSubmit={add} className="flex items-end gap-2">
        <Label className="flex flex-1 flex-col items-stretch gap-1.5">
          Add item
          <Input value={adding} onChange={(event) => setAdding(event.target.value)} placeholder="milk, eggs, or key: value" />
        </Label>
        <Button type="submit" variant="outline" disabled={busy || adding.trim() === ""}>
          Add
        </Button>
      </form>
      {error !== undefined && (
        <p role="alert" className="m-0 text-sm text-failed">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {confirming ? (
          <span ref={confirmation} tabIndex={-1} role="group" aria-label={`Delete “${list.title}”?`} className="flex flex-wrap items-center gap-2 text-sm outline-none">
            {count === 0 ? `Delete ${list.title}? It's empty.` : `Delete ${list.title} and its ${count} ${count === 1 ? "item" : "items"}?`}
            <Button size="sm" variant="destructive" disabled={busy} onClick={() => void remove()}>
              {busy ? "Deleting…" : "Delete"}
            </Button>
            <Button size="sm" variant="ghost" onClick={keep}>
              Keep
            </Button>
          </span>
        ) : (
          <Button ref={deleteButton} size="sm" variant="ghost" className="text-failed" aria-label={`Delete “${list.title}”…`} onClick={() => setConfirming(true)}>
            Delete…
          </Button>
        )}
      </div>
    </article>
  );
}

/** An entry's key or value: saved when it loses focus or on Enter, if it changed; Escape puts it back. */
function EntryField({ label, value, disabled, onSave }: { label: string; value: string; disabled: boolean; onSave: (value: string) => Promise<boolean> }) {
  const [text, setText] = useState(value);
  const save = async () => {
    if (text.trim() === value || (await onSave(text))) return;
    setText(value);
  };
  return (
    <Input
      aria-label={label}
      value={text}
      disabled={disabled}
      onChange={(event) => setText(event.target.value)}
      onBlur={() => void save()}
      onKeyDown={(event) => {
        if (event.key === "Enter") event.currentTarget.blur();
        if (event.key === "Escape") setText(value);
      }}
    />
  );
}
