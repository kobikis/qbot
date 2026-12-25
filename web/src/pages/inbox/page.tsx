import { Check, Inbox as InboxIcon, X } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";
import { Link, Route, Routes, useParams } from "react-router";
import { Page } from "@/components/shell/page";
import { Button } from "@/components/ui/button";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Textarea } from "@/components/ui/textarea";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { chatHref } from "@/pages/chat/conversations";
import { textDirection } from "@/lib/text-direction";
import {
  ALL,
  approval,
  charactersLeft,
  inboxHref,
  kindChoices,
  outcome,
  shown,
  waitingSummary,
  type Choice,
  type Proposal,
} from "./proposals";
import { QuestionButtons } from "./question-buttons";

/** How often the Inbox looks for new Proposals while it is open. */
const REFRESH_MS = 10_000;

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/**
 * The Inbox: what qbot proposes, waiting for the Owner's Approve or Reject, then the latest
 * decided ones, with a filter by kind. Deciding resumes the Task that proposed it. Each Proposal
 * also has a page of its own, `/inbox/<id>` (the link Telegram and Slack give).
 */
export default function InboxPage() {
  return (
    <Routes>
      <Route index element={<AllProposals />} />
      <Route path=":proposalId" element={<OneProposal />} />
    </Routes>
  );
}

/** One Proposal on its own page, waiting or decided, however old. */
function OneProposal() {
  const { proposalId = "" } = useParams();
  const [proposal, setProposal] = useState<Proposal>();
  const [loadError, setLoadError] = useState<string>();

  const load = useCallback(async () => {
    try {
      setProposal(await api<Proposal>(`/api/inbox/${encodeURIComponent(proposalId)}`));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, [proposalId]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Page title="Inbox" summary={proposal === undefined ? undefined : waitingSummary([proposal])}>
      <div className="flex max-w-3xl flex-col gap-4">
        <Link to="/inbox" className="w-fit text-sm text-link">
          All of the Inbox
        </Link>
        {loadError !== undefined && (
          <p role="alert" className="m-0 text-sm text-failed">
            Couldn&apos;t load that Proposal: {loadError}
          </p>
        )}
        {proposal !== undefined && (
          <ul aria-label="Proposal" className="m-0 flex list-none flex-col gap-3 p-0">
            <ProposalItem key={proposal.id} proposal={proposal} onDecided={load} />
          </ul>
        )}
      </div>
    </Page>
  );
}

function AllProposals() {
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

/**
 * One Proposal: its kind, what would happen (plain text), the Task it came from, and Approve and
 * Reject while it waits. A kind with an editable field shows it as a text box filled with what
 * the agent wrote, and a kind with a second approve button shows it beside the first. A Question
 * has a box for the Owner's answer, its suggested answers and Skip instead.
 */
function ProposalItem({ proposal, onDecided }: { proposal: Proposal; onDecided: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState(proposal.edit?.agentText ?? "");
  const textId = useId();
  const waiting = proposal.status === "waiting";
  const edit = proposal.edit ?? null;
  const question = proposal.question ?? null;
  const left = edit === null ? null : charactersLeft(text, edit.maxLength);

  async function decide(decision: "approve" | "reject", choice: Choice = "approve") {
    setBusy(true);
    try {
      const path = `/api/inbox/${encodeURIComponent(proposal.id)}/${decision}`;
      const body = decision === "approve" ? approval(proposal, choice, text) : undefined;
      await api<Proposal>(path, body === undefined ? { method: "POST" } : { method: "POST", body });
      const pressed = choice === "second" && proposal.secondLabel != null ? ` (${proposal.secondLabel})` : "";
      showToast(
        decision === "approve"
          ? { kind: "success", title: "Approved", description: `${proposal.title}${pressed}.${proposal.taskId !== null ? " qbot carries on with the Task." : ""}` }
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
        <span className={waiting ? "font-medium text-needs-you" : "font-medium"}>{proposal.kindLabel}</span>
        <Link to={inboxHref(proposal.id)} className="text-muted-foreground no-underline hover:underline" aria-label={`Open ${proposal.title} on its own page`}>
          <time dateTime={proposal.createdAt}>{when(proposal.createdAt)}</time>
        </Link>
      </div>
      <p className="m-0 text-sm font-medium break-words">{proposal.title}</p>
      {proposal.detail !== "" && (
        <p data-testid="proposal-detail" className="m-0 rounded-md bg-muted px-3 py-2 font-mono text-xs break-words whitespace-pre-wrap">
          {proposal.detail}
        </p>
      )}
      {edit !== null &&
        (waiting ? (
          <div className="flex flex-col gap-1.5">
            <label htmlFor={textId} className="text-xs font-medium text-muted-foreground">
              {edit.label}
            </label>
            <Textarea
              id={textId}
              value={text}
              rows={Math.min(12, Math.max(3, text.split("\n").length + 1))}
              disabled={busy}
              aria-invalid={left?.over === true}
              onChange={(event) => setText(event.target.value)}
            />
            <p className={left?.over === true ? "m-0 text-xs text-failed" : "m-0 text-xs text-muted-foreground"}>{left?.words}</p>
          </div>
        ) : (
          <div className="flex flex-col gap-1">
            <span className="text-xs font-medium text-muted-foreground">
              {edit.label}
              {edit.ownerText !== null && edit.ownerText !== edit.agentText ? " (as you edited it)" : ""}
            </span>
            <p data-testid="proposal-edit" dir={textDirection(edit.ownerText ?? edit.agentText)} className="m-0 rounded-md bg-muted px-3 py-2 text-sm break-words whitespace-pre-wrap">
              {edit.ownerText ?? edit.agentText}
            </p>
          </div>
        ))}
      {question !== null &&
        (waiting ? (
          question.choicesOnly !== true && <>
            <label htmlFor={textId} className="text-xs font-medium text-muted-foreground">
              Your answer
            </label>
            <Textarea id={textId} value={text} rows={2} maxLength={question.maxLength} dir={textDirection(text)} onChange={(event) => setText(event.target.value)} />
          </>
        ) : (
          question.answer !== null && (
            <p data-testid="question-answer" dir={textDirection(question.answer)} className="m-0 rounded-md bg-muted px-3 py-2 text-sm break-words whitespace-pre-wrap">
              {question.answer}
            </p>
          )
        ))}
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
      {waiting && question !== null ? (
        <QuestionButtons proposal={proposal} typed={question.choicesOnly === true ? undefined : text} onDecided={onDecided} />
      ) : waiting ? (
        <div className="flex flex-wrap gap-2 pt-1">
          <Button type="button" size="sm" disabled={busy} onClick={() => void decide("approve")}>
            <Check aria-hidden />
            {proposal.approveLabel}
          </Button>
          {proposal.secondLabel != null && (
            <Button type="button" size="sm" variant="secondary" disabled={busy} onClick={() => void decide("approve", "second")}>
              {proposal.secondLabel}
            </Button>
          )}
          <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void decide("reject")}>
            <X aria-hidden />
            Reject
          </Button>
        </div>
      ) : (
        <p role="status" className={proposal.status === "approved" ? "m-0 text-xs text-done" : "m-0 text-xs text-muted-foreground"}>
          {outcome(proposal)}
          {proposal.decidedAt !== null && ` ${when(proposal.decidedAt)}`}
        </p>
      )}
    </li>
  );
}
