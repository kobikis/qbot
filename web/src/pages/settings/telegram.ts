/** Settings → Telegram's words (qbot#21), kept apart from the section so they can be tested. */

/** What /api/telegram answers (qbot.telegram.service.TelegramView). */
export interface TelegramView {
  readonly state: "not-connected" | "connected" | "needs-attention";
  readonly bot: string | null;
  readonly paired: boolean;
  readonly problem: string | null;
  readonly privacy: string;
}

/** A one-time pairing code (qbot.telegram.service.Pairing). */
export interface TelegramPairing {
  readonly code: string;
  readonly command: string;
  readonly expiresAt: string;
}

/** The section's status line. */
export function telegramStatus(view: TelegramView): string {
  if (view.state === "not-connected") return "Not connected. qbot isn't on Telegram.";
  const bot = view.bot === null ? "the bot" : `@${view.bot}`;
  if (view.state === "needs-attention") return `${bot} needs attention: ${view.problem ?? "Telegram refused it."}`;
  return view.paired
    ? `Connected as ${bot}, paired with you: it answers only you.`
    : `Connected as ${bot}. Pair it with you next: until then it answers no one.`;
}

/** What to do with a pairing code: "Send /pair K7QX-M2PD to @kobi_qbot_bot within 10 minutes." */
export function pairingHint(pairing: TelegramPairing, bot: string | null): string {
  return `Send ${pairing.command} to ${bot === null ? "the bot" : `@${bot}`} within 10 minutes. It works once.`;
}
