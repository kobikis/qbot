import { Eye } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { Page } from "@/components/shell/page";
import { Button } from "@/components/ui/button";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { chatHref } from "@/pages/chat/conversations";
import { madeInText, watchesSummary, type Watch, type WatchList } from "./watches";

/** How often the page reads the watches again, so a check or a firing shows. */
const REFRESH_MS = 3000;

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** Sends a change to the server; says what went wrong in a toast. True when it went through. */
async function change(path: string, method = "POST"): Promise<boolean> {
  try {
    await api<unknown>(path, { method });
    return true;
  } catch (caught) {
    showToast({ kind: "error", title: "Couldn't change the watch", description: problem(caught) });
    return false;
  }
}

/**
 * The Owner's watches: each with where it looks, what it does, when it last fired and its last
 * error, to pause, resume or delete. A watch is asked for in chat (`watch mail from:… then tell
 * me`), here, in Slack or on Telegram, and waits for approval in the Inbox. What it last fired on
 * is someone else's words: shown as plain text, never Markdown.
 */
export default function WatchesPage() {
  const [list, setList] = useState<WatchList>();
  const [loadError, setLoadError] = useState<string>();
  const load = useCallback(async () => {
    try {
      setList(await api<WatchList>("/api/watches"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  return (
    <Page title="Watches" summary={list === undefined ? undefined : watchesSummary(list.watches)}>
      <div className="flex max-w-3xl flex-col gap-4">
        {loadError !== undefined && (
          <p role="alert" className="m-0 text-sm text-failed">
            Couldn&apos;t load the watches: {loadError}
          </p>
        )}
        {list !== undefined &&
          (list.watches.length === 0 ? (
            <p className="m-0 rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">
              No watches yet. Type <code className="font-mono text-xs">watch github review_requested owner/repo then tell me</code> in the chat, in
              Slack or on Telegram; it waits for your approval in the Inbox. A watch checks your mail, GitHub or calendar every 30 minutes, and tells
              you or starts a Task when something new appears.
            </p>
          ) : (
            <ul aria-label="Watches" className="m-0 flex list-none flex-col gap-2 p-0">
              {list.watches.map((watch) => (
                <WatchRow key={watch.number} watch={watch} onChanged={load} />
              ))}
            </ul>
          ))}
      </div>
    </Page>
  );
}

function WatchRow({ watch, onChanged }: { watch: Watch; onChanged: () => Promise<void> }) {
  const [confirming, setConfirming] = useState(false);
  const name = `watch #${watch.number}`;
  const path = `/api/watches/${watch.number}`;
  const act = async (verb: string) => {
    if (await change(`${path}/${verb}`)) await onChanged();
  };
  const remove = async () => {
    if (await change(path, "DELETE")) await onChanged();
  };

  return (
    <li
      aria-label={`Watch #${watch.number}`}
      className={cn(
        "flex flex-col gap-1.5 rounded-xl border border-border-subtle bg-card px-3.5 py-3 text-sm",
        watch.status === "waiting" && "border-needs-you/40",
        watch.failing && "border-l-2 border-l-failed",
      )}
    >
      <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <Eye aria-hidden className="size-3.5 text-primary" />
        <strong className="font-semibold text-foreground">#{watch.number}</strong>
        <span data-testid="watch-status">· {watch.statusText}</span>
        <span>· {madeInText(watch)}</span>
      </span>
      <p className="m-0 font-medium leading-relaxed break-words">{watch.name}</p>
      <p className="m-0 text-xs text-muted-foreground break-words">{watch.sourceText}</p>
      <p className="m-0 text-xs text-muted-foreground break-words whitespace-pre-wrap">Then: {watch.thenText}</p>
      {watch.lastFired !== null && (
        <p className="m-0 text-xs text-muted-foreground break-words" data-testid="watch-last-fired">
          Last fired <time dateTime={watch.lastFired.at}>{when(watch.lastFired.at)}</time>: {watch.lastFired.title}{" "}
          <Link to={chatHref(watch.lastFired.conversationId)} className="text-link">
            See it
          </Link>
        </p>
      )}
      {watch.lastError !== null && (
        <p className={cn("m-0 text-xs break-words", watch.failing ? "text-failed" : "text-muted-foreground")} data-testid="watch-last-error">
          Last error <time dateTime={watch.lastError.at}>{when(watch.lastError.at)}</time>: {watch.lastError.reason}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {watch.status === "waiting" && (
          <Link to="/inbox" className="text-xs text-link">
            Approve in the Inbox
          </Link>
        )}
        {watch.status === "active" && (
          <Button size="xs" variant="outline" aria-label={`Pause ${name}`} onClick={() => void act("pause")}>
            Pause
          </Button>
        )}
        {watch.status === "paused" && (
          <Button size="xs" variant="outline" aria-label={`Resume ${name}`} onClick={() => void act("resume")}>
            Resume
          </Button>
        )}
        {confirming ? (
          <span role="group" aria-label={`Delete ${name}?`} className="flex items-center gap-2 text-xs">
            Delete it?
            <Button size="xs" variant="destructive" onClick={() => void remove()}>
              Delete
            </Button>
            <Button size="xs" variant="ghost" onClick={() => setConfirming(false)}>
              Keep
            </Button>
          </span>
        ) : (
          <Button size="xs" variant="ghost" aria-label={`Delete ${name}…`} onClick={() => setConfirming(true)}>
            Delete…
          </Button>
        )}
      </div>
    </li>
  );
}
