import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api, problem } from "@/lib/api";
import { textDirection } from "@/lib/text-direction";
import { showToast } from "@/lib/toast";
import type { Proposal } from "./proposals";

/** Answers a waiting Question in the Owner's words, or skips it (no `text`). */
export async function decideQuestion(id: string, text?: string): Promise<void> {
  const path = `/api/inbox/${encodeURIComponent(id)}/${text === undefined ? "reject" : "approve"}`;
  await api<Proposal>(path, text === undefined ? { method: "POST" } : { method: "POST", body: { text } });
}

/**
 * A waiting Question's suggested answers and Skip, in the Inbox and under its Task in the chat.
 * One that only its choices answer (an MCP server's confirmation) has Reject in Skip's place.
 * `typed`, in the Inbox, is what the Owner wrote in its box: Answer sends it.
 */
export function QuestionButtons({ proposal, typed, onDecided }: { proposal: Proposal; typed?: string; onDecided: () => Promise<void> }) {
  const decision = proposal.question?.choicesOnly === true;
  const [busy, setBusy] = useState(false);

  async function decide(text?: string) {
    setBusy(true);
    try {
      await decideQuestion(proposal.id, text);
    } catch (caught) {
      showToast({ kind: "error", title: text === undefined ? decision ? "Couldn't reject it" : "Couldn't skip it" : "Couldn't answer", description: problem(caught) });
    } finally {
      setBusy(false);
      await onDecided();
    }
  }

  return (
    <div className="flex flex-wrap gap-2 pt-1">
      {typed !== undefined && (
        <Button type="button" size="sm" disabled={busy || typed.trim() === ""} onClick={() => void decide(typed)}>
          {proposal.approveLabel}
        </Button>
      )}
      {proposal.question?.choices.map((choice) => (
        <Button key={choice} type="button" size="sm" variant="secondary" disabled={busy} onClick={() => void decide(choice)}>
          <span dir={textDirection(choice)}>{choice}</span>
        </Button>
      ))}
      <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void decide()}>
        {decision ? "Reject" : "Skip"}
      </Button>
    </div>
  );
}
