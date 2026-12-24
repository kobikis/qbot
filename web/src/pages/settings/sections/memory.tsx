import { Brain, Globe, Lock } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { Markdown, webLink } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { textDirection } from "@/lib/text-direction";
import { chatHref } from "../../chat/conversations";
import {
  FORGET_EVERYTHING_WORD,
  forgottenWords,
  MEMORY_EXTERNAL_LABEL,
  MEMORY_PAGE_LIMIT,
  MEMORY_PAGE_SIZE,
  memoryPageSummary,
  memoryTitle,
  type MemoryEntry,
  type MemoryPage,
} from "../memory";
import { ReplyExamples } from "../reply-examples";
import type { SettingsSection } from "../sections";

/** How long typing in the search box waits before it searches. */
const SEARCH_DELAY_MS = 250;

type Loaded = { readonly page: MemoryPage; readonly search: string } | { readonly error: string } | undefined;

/**
 * Settings → Memory (qbot#12): what qbot remembers of its past Tasks, newest first, with search;
 * Forget one, Forget everything, and the switch that pauses new memories. A manipulated Task could
 * poison what qbot remembers, and so steer later Tasks that recall it: here the Owner sees it all.
 * Under it, the Reply examples (qbot#61), which the same pause stops.
 */
export function Memory() {
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(MEMORY_PAGE_SIZE);
  const [loaded, setLoaded] = useState<Loaded>(undefined);
  const [reloads, setReloads] = useState(0);
  // How many Reply examples there are (ReplyExamples reads them): Forget everything forgets them too.
  const [examples, setExamples] = useState(0);
  const reload = useCallback(() => setReloads((count) => count + 1), []);

  useEffect(() => {
    const timer = setTimeout(() => setSearch(typed.trim()), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [typed]);

  useEffect(() => {
    let current = true;
    const query = new URLSearchParams({ search, limit: String(limit) });
    api<MemoryPage>(`/api/memory?${query.toString()}`).then(
      (page) => current && setLoaded({ page, search }),
      (caught: unknown) => current && setLoaded({ error: problem(caught) }),
    );
    return () => {
      current = false;
    };
  }, [search, limit, reloads]);

  /** Runs a change, then reads the page again; a refusal is a toast. */
  const change = useCallback(
    async (run: () => Promise<unknown>): Promise<boolean> => {
      try {
        await run();
        return true;
      } catch (caught) {
        showToast({ kind: "error", title: "Couldn't change the memory", description: problem(caught) });
        return false;
      } finally {
        reload();
      }
    },
    [reload],
  );

  const page = loaded && "page" in loaded ? loaded.page : undefined;
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <p className="m-0 text-sm text-muted-foreground">
        What qbot remembers of each Task it answered: your request and a short summary of its answer, which later Tasks can recall. Files sent with a
        Task are remembered by name only. Forget anything that shouldn&apos;t steer later answers.
      </p>
      <PauseSwitch paused={page?.paused} onChange={(paused) => change(() => api("/api/memory/paused", { method: "PUT", body: { paused } }))} />
      <form role="search" aria-label="Search memory" className="flex items-end gap-2" onSubmit={(event: FormEvent) => (event.preventDefault(), setSearch(typed.trim()))}>
        <Label className="min-w-0 flex-1">
          Search memory
          <Input type="search" value={typed} onChange={(event) => setTyped(event.target.value)} placeholder="Words in a request or an answer" />
        </Label>
      </form>
      {loaded === undefined ? (
        <p role="status" className="m-0 text-sm text-muted-foreground">
          Reading qbot&apos;s memory…
        </p>
      ) : "error" in loaded ? (
        <p role="alert" className="m-0 rounded-xl border border-failed/40 px-4 py-3 text-sm text-failed">
          Couldn&apos;t read qbot&apos;s memory: {loaded.error}
        </p>
      ) : (
        <>
          <p role="status" aria-label="Memory summary" className="m-0 text-sm text-muted-foreground">
            {memoryPageSummary(loaded.page, loaded.search)}
          </p>
          {loaded.page.entries.length > 0 && (
            <ul aria-label="Memories" className="m-0 flex list-none flex-col gap-2 p-0">
              {loaded.page.entries.map((entry) => (
                <MemoryRow key={entry.id} entry={entry} onForget={() => change(() => api(`/api/memory/${encodeURIComponent(entry.id)}`, { method: "DELETE" }))} />
              ))}
            </ul>
          )}
          {loaded.page.entries.length < loaded.page.total && limit < MEMORY_PAGE_LIMIT && (
            <Button variant="outline" size="sm" className="self-start" onClick={() => setLimit((shown) => Math.min(shown + MEMORY_PAGE_SIZE, MEMORY_PAGE_LIMIT))}>
              Show more
            </Button>
          )}
        </>
      )}
      <ForgetEverything
        disabled={page === undefined || (page.total === 0 && search === "" && examples === 0)}
        onConfirm={() =>
          change(async () => {
            const { forgotten, replyExamples } = await api<{ forgotten: number; replyExamples: number }>("/api/memory", { method: "DELETE" });
            showToast({ kind: "success", title: forgottenWords(forgotten, replyExamples) });
          })
        }
      />
      <ReplyExamples paused={page?.paused} refresh={reloads} onCount={setExamples} />
    </div>
  );
}

/** The switch that stops new memories, for instance while testing. */
function PauseSwitch({ paused, onChange }: { paused: boolean | undefined; onChange: (paused: boolean) => Promise<unknown> }) {
  const [sending, setSending] = useState(false);
  const on = paused === true;
  return (
    <div className="flex items-center justify-between gap-4 rounded-xl border border-border-subtle bg-card px-3.5 py-3">
      <div className="flex flex-col gap-0.5">
        <span id="memory-pause-label" className="text-sm font-medium">
          Pause memory
        </span>
        <span id="memory-pause-description" className="text-xs text-muted-foreground">
          {on ? "Paused: qbot answers, but remembers nothing new." : "qbot remembers each Task it answers."}
        </span>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-labelledby="memory-pause-label"
        aria-describedby="memory-pause-description"
        disabled={paused === undefined || sending}
        onClick={async () => {
          setSending(true);
          await onChange(!on);
          setSending(false);
        }}
        className={cn(
          "relative inline-flex h-5 w-9 flex-none items-center rounded-full border border-border transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-50",
          on ? "bg-primary" : "bg-muted",
        )}
      >
        <span aria-hidden className={cn("block size-4 rounded-full bg-background shadow-sm transition-transform", on ? "translate-x-4" : "translate-x-0.5")} />
      </button>
    </div>
  );
}

function MemoryRow({ entry, onForget }: { entry: MemoryEntry; onForget: () => Promise<unknown> }) {
  const [confirming, setConfirming] = useState(false);
  const title = memoryTitle(entry);
  return (
    <li aria-label={title} className={cn("flex flex-col gap-1.5 rounded-xl border border-border-subtle bg-card px-3.5 py-3 text-sm", entry.external && "border-l-2 border-l-needs-you")}>
      <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <Brain aria-hidden className="size-3.5 text-primary" />
        <time dateTime={entry.at}>{new Date(entry.at).toLocaleString()}</time>
        <span>
          ·{" "}
          {entry.chat !== null ? (
            <Link to={chatHref(entry.chat)} className="underline-offset-2 hover:underline">
              {entry.source}
            </Link>
          ) : (
            entry.source
          )}
        </span>
        {entry.private && (
          <span className="inline-flex items-center gap-1">
            · <Lock aria-hidden className="size-3" />
            read your private data
          </span>
        )}
        {entry.external && (
          <span className="inline-flex items-center gap-1 font-medium text-needs-you">
            · <Globe aria-hidden className="size-3" />
            {MEMORY_EXTERNAL_LABEL}
          </span>
        )}
      </span>
      <p dir={textDirection(title)} className="m-0 font-medium break-words">{title}</p>
      {entry.attachments.length > 0 && <p className="m-0 text-xs text-muted-foreground">Attached: {entry.attachments.join(", ")}</p>}
      <Markdown
        source={entry.failed ? `Failed: ${entry.content}` : entry.content}
        renderLink={webLink}
        compact
        className={cn("line-clamp-4 leading-relaxed", entry.failed && "text-failed")}
      />
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {confirming ? (
          <span role="group" aria-label={`Forget “${title}”?`} className="flex items-center gap-2 text-xs">
            Forget it? qbot won&apos;t recall it again.
            <Button size="xs" variant="destructive" onClick={() => void onForget()}>
              Forget
            </Button>
            <Button size="xs" variant="ghost" onClick={() => setConfirming(false)}>
              Keep
            </Button>
          </span>
        ) : (
          <Button size="xs" variant="ghost" aria-label={`Forget “${title}”…`} onClick={() => setConfirming(true)}>
            Forget…
          </Button>
        )}
      </div>
    </li>
  );
}

/** Forget everything: asks the Owner to type a word first. */
function ForgetEverything({ disabled, onConfirm }: { disabled: boolean; onConfirm: () => Promise<boolean> }) {
  const [open, setOpen] = useState(false);
  const [word, setWord] = useState("");
  const [sending, setSending] = useState(false);
  const confirmed = word.trim().toLowerCase() === FORGET_EVERYTHING_WORD;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!confirmed || sending) return;
    setSending(true);
    const done = await onConfirm();
    setSending(false);
    if (done) {
      setOpen(false);
      setWord("");
    }
  }

  if (!open) {
    return (
      <Button type="button" variant="outline" disabled={disabled} className="self-start text-failed" onClick={() => setOpen(true)}>
        Forget everything…
      </Button>
    );
  }
  return (
    <form onSubmit={(event) => void submit(event)} aria-label="Forget everything" className="flex flex-col gap-3 rounded-xl border border-failed/40 px-3.5 py-3 text-sm">
      <p className="m-0 font-medium">Forget everything?</p>
      <p id="forget-everything-description" className="m-0 text-muted-foreground">
        qbot forgets every Task it remembers and every Reply example, and can&apos;t recall them again. Your Facts stay. This can&apos;t be undone. Type{" "}
        <strong>{FORGET_EVERYTHING_WORD}</strong> to confirm.
      </p>
      <Label>
        Type {FORGET_EVERYTHING_WORD} to confirm
        <Input autoComplete="off" value={word} onChange={(event) => setWord(event.target.value)} aria-describedby="forget-everything-description" />
      </Label>
      <div className="flex gap-2">
        <Button type="submit" variant="destructive" disabled={!confirmed || sending}>
          Forget everything
        </Button>
        <Button
          type="button"
          variant="outline"
          onClick={() => {
            setOpen(false);
            setWord("");
          }}
        >
          Cancel
        </Button>
      </div>
    </form>
  );
}

export const section: SettingsSection = { id: "memory", title: "Memory", order: 30, Component: Memory };
