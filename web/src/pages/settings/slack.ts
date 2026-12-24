/** Settings → Slack's words (qbot#20), kept apart from the section so they can be tested. */

/** What /api/slack answers (qbot.slack.routes.SlackView). Never a token. */
export interface SlackView {
  readonly state: "off" | "connecting" | "connected" | "failed";
  readonly problem: string | null;
  readonly workspace: string | null;
  readonly bot: string | null;
  readonly owner: string | null;
  readonly claimExpiresAt: string | null;
  readonly claimRefusal: string | null;
  /** Why the last chart's picture wasn't posted (qbot#86): the app lacks files:write. */
  readonly chartsProblem?: string | null;
  /** Why the last file sent to qbot wasn't read (qbot#100): the app lacks files:read. */
  readonly filesProblem?: string | null;
  readonly manifest: string;
  readonly newAppUrl: string;
}

/** A one-time claim code (qbot.slack.routes.Claim). */
export interface SlackClaim {
  readonly code: string;
  readonly expiresAt: string;
}

/** The section's status line. */
export function slackStatus(view: SlackView): string {
  if (view.state === "off") return "Not connected. qbot isn't on Slack.";
  const bot = view.bot === null ? "qbot's app" : `@${view.bot}`;
  const where = view.workspace === null ? "" : ` in ${view.workspace}`;
  if (view.state === "failed") return `${bot}${where} needs attention: ${view.problem ?? "Slack refused it."}`;
  if (view.state === "connecting") return view.problem ?? `Connecting ${bot}${where}…`;
  return view.owner === null
    ? `Connected as ${bot}${where}. Claim it next: until then it answers no one.`
    : `Connected as ${bot}${where}, claimed by you: it answers only you.`;
}

/** What to do with a claim code: "DM @qbot the words claim 482913 within 10 minutes." */
export function claimHint(claim: SlackClaim, bot: string | null): string {
  return `DM ${bot === null ? "qbot's app" : `@${bot}`} the words claim ${claim.code} within 10 minutes. It works once.`;
}
