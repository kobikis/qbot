/** Which approve button the Owner pressed: the kind's `approveLabel`, or its `secondLabel`. */
export type Choice = "approve" | "second";

/**
 * A Proposal's editable field (qbot.inbox.store.EditView): the Owner may change its text before
 * approving. The tool's strict input still checks what they leave there, up to `maxLength`.
 */
export interface Edit {
  readonly label: string;
  /** What the agent wrote: the text box starts with it. */
  readonly agentText: string;
  readonly maxLength: number;
  /** What the Owner approved with (what ran); null until approved. */
  readonly ownerText: string | null;
}

/** What a Question waits for (qbot.inbox.store.QuestionView): the Owner answers it in words. */
export interface Question {
  /** Answers qbot suggested, to tap; the Owner may always write their own. */
  readonly choices: readonly string[];
  readonly maxLength: number;
  /** The Owner's answer; null while it waits, or when they skipped it. */
  readonly answer: string | null;
  /** Only one of `choices` answers it (what an MCP server asks to confirm, qbot#121). */
  readonly choicesOnly?: boolean;
}

/**
 * A Proposal as the API sends it (qbot.inbox.store.ProposalView): one thing qbot would do, waiting
 * for the Owner's Approve or Reject. Its kind, title and detail are the app's words for the call,
 * plain text: show them as text, never as Markdown or HTML.
 */
export interface Proposal {
  readonly id: string;
  /** The Proposal kind's id ("fact"), from the area that owns it; `kindLabel` is its name. */
  readonly kind: string;
  readonly kindLabel: string;
  /** The Approve button's word for the kind ("Remember" for a Fact; "Approve" for most). */
  readonly approveLabel: string;
  /** A second approve button's word ("Save as draft"), for a kind that has one. */
  readonly secondLabel?: string | null;
  /** Which approve button was pressed, once approved. */
  readonly choice?: Choice | null;
  /** Approved with Slack's "Always allow": its tool is On since (ADR-0004). */
  readonly always?: boolean;
  /** The field the Owner may edit first, for a kind that has one. */
  readonly edit?: Edit | null;
  /** Set for a Question (qbot#116): the Owner answers or skips it, rather than approving it. */
  readonly question?: Question | null;
  readonly title: string;
  /** Exactly what would happen. */
  readonly detail: string;
  readonly status: "waiting" | "approved" | "rejected";
  readonly createdAt: string;
  readonly decidedAt: string | null;
  /** The Task that proposed it; null for one qbot made from your own words (a watch asked for in chat). */
  readonly taskId: string | null;
  readonly taskText: string | null;
  /** Its Task's Conversation, which the link opens; null for a Task from before Conversations. */
  readonly conversationId: string | null;
  /** For one with no Task: the page that shows what it is about. */
  readonly see?: { readonly label: string; readonly path: string } | null;
}

/** The filter that shows every kind. */
export const ALL = "all";

export interface KindChoice {
  readonly value: string;
  readonly label: string;
}

/** All, then each kind in the list once, in the order they first come. */
export function kindChoices(proposals: readonly Proposal[]): KindChoice[] {
  const kinds = new Map<string, string>();
  for (const proposal of proposals) if (!kinds.has(proposal.kind)) kinds.set(proposal.kind, proposal.kindLabel);
  return [{ value: ALL, label: "All" }, ...[...kinds].map(([value, label]) => ({ value, label }))];
}

export function shown(proposals: readonly Proposal[], kind: string): readonly Proposal[] {
  return kind === ALL ? proposals : proposals.filter((proposal) => proposal.kind === kind);
}

/** "2 waiting", or "Nothing waiting". */
export function waitingSummary(proposals: readonly Proposal[]): string {
  const waiting = proposals.filter((proposal) => proposal.status === "waiting").length;
  return waiting === 0 ? "Nothing waiting" : `${waiting} waiting`;
}

/** The web Inbox's page for one Proposal (qbot.inbox.store.inbox_path): the link a chat gives. */
export function inboxHref(id: string): string {
  return `/inbox/${encodeURIComponent(id)}`;
}

/**
 * What approving sends: nothing for a kind with neither a second button nor an editable field
 * (as before), else the button pressed and, for an editable one, the Owner's text.
 */
export function approval(proposal: Proposal, choice: Choice, text: string): { choice: Choice; text?: string } | undefined {
  if (proposal.edit == null && proposal.secondLabel == null) return undefined;
  return proposal.edit == null ? { choice } : { choice, text };
}

/** How it was decided: "Approved", "Rejected", or "Approved (Save as draft)" for a kind with a second button; a Question is "Answered" or "Skipped" ("Rejected" when only its choices answer it). */
export function outcome(proposal: Proposal): string {
  if (proposal.question != null && proposal.status !== "rejected") return "Answered";
  if (proposal.question != null && proposal.question.choicesOnly !== true) return "Skipped";
  if (proposal.status === "rejected") return "Rejected";
  if (proposal.always === true) return "Always allowed";
  if (proposal.secondLabel == null) return "Approved";
  return `Approved (${proposal.choice === "second" ? proposal.secondLabel : proposal.approveLabel})`;
}

/** "120 of 200 characters", and whether the text is past the field's cap. */
export function charactersLeft(text: string, maxLength: number): { words: string; over: boolean } {
  const length = [...text].length;
  return { words: `${length.toLocaleString()} of ${maxLength.toLocaleString()} characters`, over: length > maxLength };
}
