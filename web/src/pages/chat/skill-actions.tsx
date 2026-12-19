import { useState } from "react";
import { Button } from "@/components/ui/button";
import { api, problem } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Task } from "./tasks";

/** A question under an answer (qbot.skills.proposals.OfferView): a Schedule's suggestion to save
 * its request as a Skill, or, once that Skill is added, the offer to switch the Schedule to it.
 * Its words and button labels are the app's. */
export interface SkillOffer {
  readonly id: string;
  readonly taskId: string;
  readonly kind: "draft" | "switch";
  readonly status: "waiting" | "accepted" | "declined";
  readonly schedule: number;
  readonly skill: string | null;
  readonly draftTaskId: string | null;
  readonly line: string;
  readonly yes: string;
  readonly no: string;
}

/** What the chat shows under answers: the offers, and the Tasks that draft a Skill. */
export interface SkillChat {
  readonly offers: readonly SkillOffer[];
  readonly drafts: readonly string[];
}

export const SAVE_AS_SKILL = "Save as skill";

/** Whether Save as skill goes under this Task: answered, and not itself drafting a Skill. */
export function canSaveAsSkill(task: Task, chat: SkillChat | undefined): boolean {
  return task.status === "done" && task.answer !== null && chat !== undefined && !chat.drafts.includes(task.id);
}

/**
 * Save as skill under an answer: a Task drafts a Skill from the request and the answer, which then
 * waits for the Owner's approval in the Inbox. `onDrafting` gets that Task.
 */
export function SaveAsSkill({ task, onDrafting }: { task: Task; onDrafting: (task: Task) => void }) {
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();

  async function save() {
    setSending(true);
    setError(undefined);
    try {
      onDrafting(await api<Task>("/api/skills/save", { body: { taskId: task.id } }));
    } catch (caught) {
      setError(problem(caught));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="xs" variant="outline" disabled={sending} onClick={() => void save()}>
        {SAVE_AS_SKILL}
      </Button>
      {error !== undefined && (
        <span role="alert" className="text-sm text-failed">
          {error}
        </span>
      )}
    </div>
  );
}

/** An offer under an answer, with its two buttons while it waits. Draft it starts a drafting Task
 * (`onDrafting`); `onDecided` reloads the offers. */
export function SkillOfferBox({
  offer,
  onDecided,
  onDrafting,
}: {
  offer: SkillOffer;
  onDecided: () => void;
  onDrafting: (task: Task) => void;
}) {
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();

  async function decide(accept: boolean) {
    setSending(true);
    setError(undefined);
    try {
      const decided = await api<{ offer: SkillOffer; task: Task | null }>(
        `/api/skills/offers/${encodeURIComponent(offer.id)}/${accept ? "accept" : "decline"}`,
        { method: "POST" },
      );
      if (decided.task !== null) onDrafting(decided.task);
      onDecided();
    } catch (caught) {
      setError(problem(caught));
    } finally {
      setSending(false);
    }
  }

  return (
    <div
      role="group"
      aria-label={offer.line}
      className={cn(
        "flex flex-wrap items-center gap-2 rounded-lg border border-border-subtle bg-background px-3 py-2 text-sm",
        offer.status === "waiting" && "border-needs-you/40",
      )}
    >
      <span className="min-w-0 flex-1 break-words">{offer.line}</span>
      {offer.status === "waiting" && (
        <span className="flex items-center gap-2">
          <Button size="xs" disabled={sending} onClick={() => void decide(true)}>
            {offer.yes}
          </Button>
          <Button size="xs" variant="ghost" disabled={sending} onClick={() => void decide(false)}>
            {offer.no}
          </Button>
        </span>
      )}
      {error !== undefined && (
        <span role="alert" className="w-full text-failed">
          {error}
        </span>
      )}
    </div>
  );
}
