import { Check, Inbox as InboxIcon, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { Page } from "@/components/shell/page";
import { Button } from "@/components/ui/button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { chatHref } from "@/pages/chat/conversations";
import { ALL, kindChoices, shown, waitingSummary, type Proposal } from "./proposals";

/** How often the Inbox looks for new Proposals while it is open. */
const REFRESH_MS = 10_000;

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/**
 * The Inbox: what qbot proposes, waiting for the Owner's Approve or Reject, then the latest
 * decided ones, with a filter by kind. Deciding resumes the Task that proposed it.
 */
export default function InboxPage() {
  const [proposals, setProposals] = useState<readonly Proposal[]>();
  const [loadError, setLoadError] = useState<string>();
  const [kind, setKind] = useState(ALL);

  const load = useCallback(async () => {
    try {
      setProposals((await api<{ proposals: Proposal[] }>("/api/inbox")).proposals);
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), REFRESH_MS);
    const onFocus = () => void load();
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [load]);

  const choices = kindChoices(proposals ?? []);
  const filter = choices.some((choice) => choice.value === kind) ? kind : ALL;
  const listed = shown(proposals ?? [], filter);
  const waiting = listed.filter((proposal) => proposal.status === "waiting");
  const decided = listed.filter((proposal) => proposal.status !== "waiting");

  return (
    <Page title="Inbox" summary={proposals === undefined ? undefined : waitingSummary(proposals)}>
      <div className="flex max-w-3xl flex-col gap-6">
        {loadError !== undefined && (
          <p role="alert" className="m-0 text-sm text-failed">
            Couldn&apos;t load the Inbox: {loadError}
          </p>
        )}
        {proposals !== undefined && proposals.length === 0 && (
          <div className="flex flex-col items-center gap-1 rounded-xl border border-dashed border-border px-6 py-10 text-center">
            <InboxIcon aria-hidden className="size-5 text-muted-foreground" />
            <p className="m-0 text-sm text-foreground">Nothing is waiting on you.</p>
            <p className="m-0 text-sm text-muted-foreground">What qbot proposes waits here for your Approve or Reject.</p>
          </div>
        )}
        {proposals !== undefined && proposals.length > 0 && (
          <>
            {choices.length > 2 && <SegmentedControl label="Show" choices={choices} value={filter} onChange={setKind} />}
            <section aria-labelledby="waiting-heading" className="flex flex-col gap-3">
              <h2 id="waiting-heading" className="m-0 text-sm font-semibold">
                Waiting
              </h2>
              {waiting.length === 0 ? (
                <p className="m-0 text-sm text-muted-foreground">Nothing is waiting on you.</p>
              ) : (
                <ul aria-label="Waiting proposals" className="m-0 flex list-none flex-col gap-3 p-0">
                  {waiting.map((proposal) => (
                    <ProposalItem key={proposal.id} proposal={proposal} onDecided={load} />
                  ))}
                </ul>
              )}
            </section>
            {decided.length > 0 && (
              <section aria-labelledby="decided-heading" className="flex flex-col gap-3">
                <h2 id="decided-heading" className="m-0 text-sm font-semibold">
                  Decided
                </h2>
                <ul aria-label="Decided proposals" className="m-0 flex list-none flex-col gap-3 p-0">
                  {decided.map((proposal) => (
                    <ProposalItem key={proposal.id} proposal={proposal} onDecided={load} />
                  ))}
                </ul>
              </section>
            )}
          </>
        )}
      </div>
    </Page>
  );
}

/** One Proposal: its kind, what would happen (plain text), the Task it came from, and Approve and Reject while it waits. */
function ProposalItem({ proposal, onDecided }: { proposal: Proposal; onDecided: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);

  async function decide(decision: "approve" | "reject") {
    setBusy(true);
    try {
      await api<Proposal>(`/api/inbox/${encodeURIComponent(proposal.id)}/${decision}`, { method: "POST" });
      showToast(
        decision === "approve"
          ? { kind: "success", title: "Approved", description: `${proposal.title}.${proposal.taskId !== null ? " qbot carries on with the Task." : ""}` }
          : { kind: "info", title: "Rejected", description: `${proposal.title}.${proposal.taskId !== null ? " qbot is told you said no." : ""}` },
      );
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't decide", description: problem(caught) });
    } finally {
      setBusy(false);
      await onDecided();
    }
  }

  return (
    <li aria-label={proposal.title} className="flex min-w-0 flex-col gap-2 rounded-xl border border-border-subtle bg-card px-4 py-3">
      <div className="flex items-baseline justify-between gap-3 text-xs text-muted-foreground">
        <span className={proposal.status === "waiting" ? "font-medium text-needs-you" : "font-medium"}>{proposal.kindLabel}</span>
        <time dateTime={proposal.createdAt}>{when(proposal.createdAt)}</time>
      </div>
      <p className="m-0 text-sm font-medium break-words">{proposal.title}</p>
      {proposal.detail !== "" && (
        <p data-testid="proposal-detail" className="m-0 rounded-md bg-muted px-3 py-2 font-mono text-xs break-words whitespace-pre-wrap">
          {proposal.detail}
        </p>
      )}
      {proposal.taskId !== null ? (
        <p className="m-0 truncate text-xs text-muted-foreground">
          From your Task:{" "}
          <Link to={chatHref(proposal.conversationId)} className="text-link">
            {proposal.taskText}
          </Link>
        </p>
      ) : (
        proposal.see != null && (
          <p className="m-0 truncate text-xs">
            <Link to={proposal.see.path} className="text-link">
              {proposal.see.label}
            </Link>
          </p>
        )
      )}
      {proposal.status === "waiting" ? (
        <div className="flex gap-2 pt-1">
          <Button type="button" size="sm" disabled={busy} onClick={() => void decide("approve")}>
            <Check aria-hidden />
            {proposal.approveLabel}
          </Button>
          <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void decide("reject")}>
            <X aria-hidden />
            Reject
          </Button>
        </div>
      ) : (
        <p role="status" className={proposal.status === "approved" ? "m-0 text-xs text-done" : "m-0 text-xs text-muted-foreground"}>
          {proposal.status === "approved" ? "Approved" : "Rejected"}
          {proposal.decidedAt !== null && ` ${when(proposal.decidedAt)}`}
        </p>
      )}
    </li>
  );
}
