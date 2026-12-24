import { Mail } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { textDirection } from "@/lib/text-direction";

/** One edited Send, as /api/replies/examples sends it (qbot.replies.routes): qbot's draft, and what the Owner sent. */
export interface ReplyExample {
  readonly id: string;
  readonly to: string;
  readonly subject: string;
  readonly draft: string;
  readonly sent: string;
  /** When it was kept (UTC ISO). */
  readonly keptAt: string;
}

export interface ReplyExamplesPage {
  readonly examples: readonly ReplyExample[];
  /** Memory's pause: while it is on, no new example is kept. */
  readonly paused: boolean;
}

/** The most examples qbot keeps (qbot.replies.examples.KEPT). */
export const REPLY_EXAMPLES_KEPT = 20;

type Loaded = { readonly page: ReplyExamplesPage } | { readonly error: string } | undefined;

/**
 * Settings → Memory's Reply examples (qbot#61): what the Owner changed in qbot's Replies before Send,
 * newest first, which the agent reads (`reply_examples`) to draft in their voice. Forget one or all
 * (Memory's Forget everything forgets them too);
 * Memory's pause (`paused`, from the Memory section) keeps new ones from being kept.
 */
export function ReplyExamples({
  paused,
  refresh = 0,
  onCount,
}: {
  paused: boolean | undefined;
  /** Changes when the Memory section changed something (Forget everything): read them again. */
  refresh?: number;
  /** How many there are, each time they are read. */
  onCount?: (count: number) => void;
}) {
  const [loaded, setLoaded] = useState<Loaded>(undefined);
  const [reloads, setReloads] = useState(0);
  const [confirmingAll, setConfirmingAll] = useState(false);

  useEffect(() => {
    let current = true;
    api<ReplyExamplesPage>("/api/replies/examples").then(
      (page) => {
        if (!current) return;
        setLoaded({ page });
        onCount?.(page.examples.length);
      },
      (caught: unknown) => current && setLoaded({ error: problem(caught) }),
    );
    return () => {
      current = false;
    };
  }, [reloads, refresh, onCount]);

  const change = useCallback(async (run: () => Promise<unknown>) => {
    try {
      await run();
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't forget it", description: problem(caught) });
    } finally {
      setConfirmingAll(false);
      setReloads((count) => count + 1);
    }
  }, []);

  const page = loaded && "page" in loaded ? loaded.page : undefined;
  const isPaused = paused ?? page?.paused ?? false;
  return (
    <section aria-labelledby="reply-examples-heading" className="flex flex-col gap-3 border-t border-border-subtle pt-4">
      <h3 id="reply-examples-heading" className="m-0 text-sm font-semibold">
        Reply examples
      </h3>
      <p className="m-0 text-sm text-muted-foreground">
        When you edit one of qbot&apos;s Replies before Send, qbot keeps its draft and what you sent, the last {REPLY_EXAMPLES_KEPT}, and reads them when it
        drafts the next one, to write as you do.
        {isPaused && " Memory is paused: no new example is kept."}
      </p>
      {loaded === undefined ? (
        <p role="status" className="m-0 text-sm text-muted-foreground">
          Reading the examples…
        </p>
      ) : "error" in loaded ? (
        <p role="alert" className="m-0 rounded-xl border border-failed/40 px-4 py-3 text-sm text-failed">
          Couldn&apos;t read the examples: {loaded.error}
        </p>
      ) : loaded.page.examples.length === 0 ? (
        <p role="status" className="m-0 text-sm text-muted-foreground">
          No examples yet.
        </p>
      ) : (
        <>
          <ul aria-label="Reply examples" className="m-0 flex list-none flex-col gap-2 p-0">
            {loaded.page.examples.map((example) => (
              <ExampleRow
                key={example.id}
                example={example}
                onForget={() => change(() => api(`/api/replies/examples/${encodeURIComponent(example.id)}`, { method: "DELETE" }))}
              />
            ))}
          </ul>
          {confirmingAll ? (
            <span role="group" aria-label="Forget all reply examples?" className="flex flex-wrap items-center gap-2 text-xs">
              Forget all {loaded.page.examples.length} examples? qbot drafts without them.
              <Button
                size="xs"
                variant="destructive"
                onClick={() =>
                  void change(async () => {
                    const { forgotten } = await api<{ forgotten: number }>("/api/replies/examples", { method: "DELETE" });
                    showToast({ kind: "success", title: forgotten === 1 ? "Forgot 1 example" : `Forgot ${forgotten} examples` });
                  })
                }
              >
                Forget all
              </Button>
              <Button size="xs" variant="ghost" onClick={() => setConfirmingAll(false)}>
                Keep
              </Button>
            </span>
          ) : (
            <Button type="button" variant="outline" size="sm" className="self-start text-failed" onClick={() => setConfirmingAll(true)}>
              Forget all examples…
            </Button>
          )}
        </>
      )}
    </section>
  );
}

function ExampleRow({ example, onForget }: { example: ReplyExample; onForget: () => Promise<unknown> }) {
  const title = `To ${example.to}: ${example.subject}`;
  return (
    <li aria-label={title} className="flex flex-col gap-1.5 rounded-xl border border-border-subtle bg-card px-3.5 py-3 text-sm">
      <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <Mail aria-hidden className="size-3.5 text-primary" />
        <time dateTime={example.keptAt}>{new Date(example.keptAt).toLocaleString()}</time>
      </span>
      <p className="m-0 font-medium break-words">{title}</p>
      <span className="text-xs font-medium text-muted-foreground">qbot&apos;s draft</span>
      <p data-testid="example-draft" dir={textDirection(example.draft)} className="m-0 line-clamp-4 rounded-md bg-muted px-3 py-2 break-words whitespace-pre-wrap">
        {example.draft}
      </p>
      <span className="text-xs font-medium text-muted-foreground">You sent</span>
      <p data-testid="example-sent" dir={textDirection(example.sent)} className="m-0 line-clamp-4 rounded-md bg-muted px-3 py-2 break-words whitespace-pre-wrap">
        {example.sent}
      </p>
      <div className="pt-1">
        <Button size="xs" variant="ghost" aria-label={`Forget “${title}”`} onClick={() => void onForget()}>
          Forget
        </Button>
      </div>
    </li>
  );
}
