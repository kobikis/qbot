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
