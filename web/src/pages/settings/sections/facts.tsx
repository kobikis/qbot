import { ArrowDown, ArrowUp } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, problem } from "@/lib/api";
import type { SettingsSection } from "../sections";

/** A Fact as the API sends it (qbot.facts.routes): the Owner's own words, shown as text. */
interface Fact {
  readonly id: string;
  readonly text: string;
}

/** Every answer of /api/facts: the whole list, in order, and its limits. */
interface FactsReply {
  readonly facts: readonly Fact[];
  readonly max: number;
  readonly maxLength: number;
}

/** Twin of qbot.facts.store.PRIVACY_NOTE. */
const PRIVACY_NOTE =
  "Facts go with every question and can end up in web searches and MCP calls, so don't put secrets or sensitive details there; keep those in Notes.";

type Change = (path: string, method: "POST" | "PATCH" | "DELETE", body?: unknown) => Promise<boolean>;

/**
 * Settings → Facts (qbot#11): the short list of facts and standing instructions the Owner writes,
 * given to every Task in this order. Add, edit, move and delete; each change answers with the
 * whole list, which is shown.
 */
export function Facts() {
  const [reply, setReply] = useState<FactsReply>();
  const [loadError, setLoadError] = useState<string>();
  const [error, setError] = useState<string>();
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);

  useEffect(() => {
    let current = true;
    api<FactsReply>("/api/facts").then(
      (loaded) => current && setReply(loaded),
      (caught: unknown) => current && setLoadError(problem(caught)),
    );
    return () => {
      current = false;
    };
  }, []);

  const change = useCallback<Change>(async (path, method, body) => {
    setSending(true);
    try {
      setReply(await api<FactsReply>(path, { method, body }));
      setError(undefined);
      return true;
    } catch (caught) {
      setError(problem(caught));
      return false;
    } finally {
      setSending(false);
    }
  }, []);

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (await change("/api/facts", "POST", { text })) setText("");
  }

  const facts = reply?.facts;
  const max = reply?.max ?? 50;
  const maxLength = reply?.maxLength ?? 300;
  return (
    <div className="flex flex-col gap-4">
      <p id="facts-description" className="m-0 text-sm text-muted-foreground">
        Facts and standing instructions you write (&ldquo;my manager is Dana&rdquo;, &ldquo;answer in Hebrew&rdquo;), given to every Task in this order: at
        most {max}, {maxLength} characters each. {PRIVACY_NOTE} In the chat, <code className="font-mono text-xs text-foreground">remember …</code> adds one,{" "}
        <code className="font-mono text-xs text-foreground">facts</code> lists them and <code className="font-mono text-xs text-foreground">forget fact 3</code>{" "}
        removes one.
      </p>
      {loadError !== undefined ? (
        <p role="alert" className="m-0 text-sm text-failed">
          Couldn&apos;t read your facts: {loadError}
        </p>
      ) : facts === undefined ? (
        <p role="status" className="m-0 text-sm text-muted-foreground">
          Reading your facts…
        </p>
      ) : facts.length === 0 ? (
        <p className="m-0 text-sm text-muted-foreground">No facts yet.</p>
      ) : (
        <ol aria-label="Facts" className="m-0 flex list-none flex-col gap-1.5 p-0">
          {facts.map((fact, index) => (
            <FactRow key={fact.id} fact={fact} number={index + 1} last={index === facts.length - 1} maxLength={maxLength} disabled={sending} change={change} />
          ))}
        </ol>
      )}
      {error !== undefined && (
        <p role="alert" className="m-0 text-sm text-failed">
          {error}
        </p>
      )}
      <form onSubmit={(event) => void add(event)} aria-label="Add a fact" className="flex flex-wrap items-end gap-2">
        <Label className="min-w-0 flex-1">
          New fact
          <Input
            value={text}
            maxLength={maxLength}
            onChange={(event) => setText(event.target.value)}
            placeholder="The cabin is in Metula"
            aria-describedby="facts-description"
          />
        </Label>
        <Button type="submit" disabled={sending || text.trim() === "" || (facts?.length ?? 0) >= max}>
          Add fact
        </Button>
      </form>
    </div>
  );
}

/** One Fact: its number and words, moved up or down, edited in place, or deleted. */
function FactRow({
  fact,
  number,
  last,
  maxLength,
  disabled,
  change,
}: {
  fact: Fact;
  number: number;
  last: boolean;
  maxLength: number;
  disabled: boolean;
  change: Change;
}) {
  const [editing, setEditing] = useState<string>();
  const path = `/api/facts/${encodeURIComponent(fact.id)}`;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (editing !== undefined && (await change(path, "PATCH", { text: editing }))) setEditing(undefined);
  }

  return (
    <li aria-label={`Fact ${number}`} className="flex min-w-0 items-center gap-2 rounded-lg border border-border-subtle bg-card px-2.5 py-1.5 text-sm">
      <span aria-hidden className="w-5 shrink-0 font-mono text-xs text-muted-foreground">
        {number}.
      </span>
      {editing === undefined ? (
        <>
          <span className="min-w-0 flex-1 break-words">{fact.text}</span>
          <Button
            size="icon-xs"
            variant="ghost"
            aria-label={`Move fact ${number} up`}
            disabled={disabled || number === 1}
            onClick={() => void change(`${path}/move`, "POST", { to: number - 2 })}
          >
            <ArrowUp aria-hidden />
          </Button>
          <Button size="icon-xs" variant="ghost" aria-label={`Move fact ${number} down`} disabled={disabled || last} onClick={() => void change(`${path}/move`, "POST", { to: number })}>
            <ArrowDown aria-hidden />
          </Button>
          <Button size="xs" variant="ghost" aria-label={`Edit fact ${number}`} onClick={() => setEditing(fact.text)}>
            Edit
          </Button>
          <Button size="xs" variant="ghost" className="text-failed" aria-label={`Delete fact ${number}`} disabled={disabled} onClick={() => void change(path, "DELETE")}>
            Delete
          </Button>
        </>
      ) : (
        <form onSubmit={(event) => void save(event)} aria-label={`Edit fact ${number}`} className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
          <Input aria-label={`Fact ${number}`} value={editing} maxLength={maxLength} onChange={(event) => setEditing(event.target.value)} autoFocus className="min-w-0 flex-1" />
          <Button type="submit" size="xs" disabled={disabled || editing.trim() === ""}>
            Save
          </Button>
          <Button type="button" size="xs" variant="ghost" onClick={() => setEditing(undefined)}>
            Cancel
          </Button>
        </form>
      )}
    </li>
  );
}

export const section: SettingsSection = { id: "facts", title: "Facts", order: 20, Component: Facts };
