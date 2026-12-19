import { describe, expect, it } from "vitest";
import { claimHint, slackStatus, type SlackView } from "./slack";

function view(overrides: Partial<SlackView> = {}): SlackView {
  return {
    state: "connected",
    problem: null,
    workspace: "Kobi's",
    bot: "qbot",
    owner: "U0OWNER",
    claimExpiresAt: null,
    claimRefusal: null,
    manifest: "{}",
    newAppUrl: "https://api.slack.com/apps?new_app=1",
    ...overrides,
  };
}

describe("slackStatus", () => {
  it("says whether the app runs and whom it answers", () => {
    expect(slackStatus(view({ state: "off", bot: null, workspace: null, owner: null }))).toBe("Not connected. qbot isn't on Slack.");
    expect(slackStatus(view({ owner: null }))).toBe("Connected as @qbot in Kobi's. Claim it next: until then it answers no one.");
    expect(slackStatus(view())).toBe("Connected as @qbot in Kobi's, claimed by you: it answers only you.");
  });

  it("says why it needs attention, and when it is connecting", () => {
    expect(slackStatus(view({ state: "failed", problem: "This app token was revoked." }))).toBe(
      "@qbot in Kobi's needs attention: This app token was revoked.",
    );
    expect(slackStatus(view({ state: "connecting" }))).toBe("Connecting @qbot in Kobi's…");
    expect(slackStatus(view({ state: "connecting", problem: "Lost the connection to Slack; trying again." }))).toBe(
      "Lost the connection to Slack; trying again.",
    );
  });
});

describe("claimHint", () => {
  it("names the words to DM and the bot", () => {
    expect(claimHint({ code: "482913", expiresAt: "" }, "qbot")).toBe("DM @qbot the words claim 482913 within 10 minutes. It works once.");
  });
});
