import { describe, expect, it } from "vitest";
import { answersOnChoices, EMPTY_SCHEDULE_DRAFT, modelChoices, scheduleBody, scheduleDraft, type Schedule } from "./schedules";

const schedule: Schedule = {
  number: 3,
  text: "Summarise my mail",
  rule: { kind: "weekly", days: ["mon", "fri"], time: "07:30" },
  timeZone: "Asia/Jerusalem",
  skipIf: { kind: "unread-mail", from: "dana@example.com" },
  status: "active",
  madeIn: "page",
  answersOn: "slack",
  answersWhere: "answers on Slack",
  model: "claude-sonnet-5-6",
  runsOn: "runs on Sonnet 5.6",
  createdAt: "2026-12-03T05:00:00+00:00",
  nextRunAt: "2026-12-04T05:30:00+00:00",
  lastRun: null,
  tracked: [],
  when: "every Monday and Friday at 07:30 (Asia/Jerusalem)",
  nextRun: "Next run Fri 4 Dec, 07:30",
  lastResult: "Hasn't run yet",
};

describe("the Schedules form", () => {
  it("sends the rule its repeat picks, and no skip check when both fields are empty", () => {
    expect(scheduleBody({ ...EMPTY_SCHEDULE_DRAFT, text: "  Weather  " })).toEqual({
      text: "Weather",
      rule: { kind: "daily", time: "08:00" },
      skipIf: null,
      answersOn: "web",
      model: null,
    });
    expect(scheduleBody({ ...EMPTY_SCHEDULE_DRAFT, repeat: "once", date: "2026-12-24", time: "09:00" }).rule).toEqual({
      kind: "once",
      date: "2026-12-24",
      time: "09:00",
    });
    expect(scheduleBody({ ...EMPTY_SCHEDULE_DRAFT, repeat: "monthly", day: "15" }).rule).toEqual({ kind: "monthly", day: 15, time: "08:00" });
  });

  it("sends a skip check with what was filled in", () => {
    expect(scheduleBody({ ...EMPTY_SCHEDULE_DRAFT, skipMatching: " invoice " }).skipIf).toEqual({ kind: "unread-mail", matching: "invoice" });
  });

  it("is filled in with a schedule's values to edit it", () => {
    const draft = scheduleDraft(schedule);
    expect(draft).toMatchObject({ text: "Summarise my mail", repeat: "weekly", days: ["mon", "fri"], time: "07:30", skipFrom: "dana@example.com", skipMatching: "" });
    expect(scheduleBody(draft)).toEqual({ text: "Summarise my mail", rule: schedule.rule, skipIf: schedule.skipIf, answersOn: "slack", model: "claude-sonnet-5-6" });
  });
});

describe("where a schedule answers", () => {
  it("offers the web and the Surfaces set up for the Owner", () => {
    expect(answersOnChoices(["slack"], "web").map((choice) => choice.value)).toEqual(["web", "slack"]);
    expect(answersOnChoices(["slack", "telegram"], "web").map((choice) => choice.label)).toEqual([
      "The web only",
      "Slack",
      "Telegram",
    ]);
  });

  it("keeps offering where an edited schedule answers now, even once that Surface is gone", () => {
    expect(answersOnChoices([], "telegram").map((choice) => choice.value)).toEqual(["web", "telegram"]);
  });
});

describe("which model a schedule runs on", () => {
  const models = [{ id: "claude-sonnet-5-6", label: "Sonnet 5.6" }];

  it("offers the routine model by its name now, then each model", () => {
    expect(modelChoices({ models, routineModel: "Haiku 5.5" })).toEqual([{ id: "", label: "Routine model (now Haiku 5.5)" }, ...models]);
  });

  it("offers nothing on Ollama, or before the list loads", () => {
    expect(modelChoices({ models: [], routineModel: "Haiku 5.5" })).toEqual([]);
    expect(modelChoices(undefined)).toEqual([]);
  });
});
