import { describe, expect, it } from "vitest";
import { pairingHint, telegramStatus, type TelegramView } from "./telegram";

function view(overrides: Partial<TelegramView> = {}): TelegramView {
  return { state: "connected", bot: "kobi_qbot_bot", paired: true, problem: null, privacy: "", ...overrides };
}

describe("telegramStatus", () => {
  it("says whether the bot runs and whom it answers", () => {
    expect(telegramStatus(view({ state: "not-connected", bot: null, paired: false }))).toBe("Not connected. qbot isn't on Telegram.");
    expect(telegramStatus(view({ paired: false }))).toBe("Connected as @kobi_qbot_bot. Pair it with you next: until then it answers no one.");
    expect(telegramStatus(view())).toBe("Connected as @kobi_qbot_bot, paired with you: it answers only you.");
  });

  it("says why it needs attention", () => {
    expect(telegramStatus(view({ state: "needs-attention", problem: "Telegram refused the bot token." }))).toBe(
      "@kobi_qbot_bot needs attention: Telegram refused the bot token.",
    );
  });
});

describe("pairingHint", () => {
  it("names the command and the bot", () => {
    expect(pairingHint({ code: "K7QX-M2PD", command: "/pair K7QX-M2PD", expiresAt: "" }, "kobi_qbot_bot")).toBe(
      "Send /pair K7QX-M2PD to @kobi_qbot_bot within 10 minutes. It works once.",
    );
  });
});
