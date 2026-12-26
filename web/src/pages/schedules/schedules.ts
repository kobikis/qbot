/** Schedules as the API sends them (qbot.schedules.service.ScheduleView), and the form's draft.
 * The words (`when`, `nextRun`, `lastResult`, each value's `text`) are the server's, so every
 * Surface says the same. Tracked names and units are the model's words: show them as text only. */

export type Weekday = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";
export const WEEKDAYS: readonly Weekday[] = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

export type ScheduleRule =
  | { readonly kind: "once"; readonly date: string; readonly time: string }
  | { readonly kind: "daily"; readonly time: string }
  | { readonly kind: "weekdays"; readonly time: string }
  | { readonly kind: "weekly"; readonly days: readonly Weekday[]; readonly time: string }
  | { readonly kind: "monthly"; readonly day: number; readonly time: string };

export interface SkipCheck {
  readonly kind: "unread-mail";
  readonly from?: string;
  readonly matching?: string;
}

export interface TrackedPoint {
  readonly date: string;
  readonly value: number;
  readonly text: string;
}

export interface TrackedSeries {
  readonly name: string;
  readonly unit: string | null;
  readonly points: readonly TrackedPoint[];
}

export type ScheduleStatus = "waiting" | "active" | "paused" | "finished";

/** A Surface qbot answers the Owner on besides the web. */
export type Surface = "slack" | "telegram";

/** Where a Schedule's runs answer: on the web only, or also on a Surface. */
export type AnswersOn = "web" | Surface;

const ANSWERS_ON_LABELS: Readonly<Record<AnswersOn, string>> = {
  web: "The web only",
  slack: "Slack",
  telegram: "Telegram",
};

/** What the form's "Answers on" offers: the web, the Surfaces set up for the Owner, and where the
 * schedule answers now (so an edit can keep it, even once that Surface is gone). */
export function answersOnChoices(
  surfaces: readonly Surface[],
  current: AnswersOn,
): readonly { readonly value: AnswersOn; readonly label: string }[] {
  const values: AnswersOn[] = ["web", ...surfaces];
  if (!values.includes(current)) values.push(current);
  return values.map((value) => ({ value, label: ANSWERS_ON_LABELS[value] }));
}

export interface Schedule {
  readonly number: number;
  readonly text: string;
  readonly rule: ScheduleRule;
  readonly timeZone: string;
  readonly skipIf: SkipCheck | null;
  readonly status: ScheduleStatus;
  readonly madeIn: "page" | "chat";
  readonly answersOn: AnswersOn;
  /** The server's words, e.g. "answers on Slack". */
  readonly answersWhere: string;
  /** The Claude model the Owner picked for its runs; null: the routine model. */
  readonly model: string | null;
  /** The server's words, e.g. "runs on Sonnet 5.6", when they picked one. */
  readonly runsOn: string | null;
  readonly createdAt: string;
  readonly nextRunAt: string | null;
  readonly lastRun: { readonly at: string; readonly outcome: "ran" | "skipped" } | null;
  readonly tracked: readonly TrackedSeries[];
  readonly when: string;
  readonly nextRun: string;
  readonly lastResult: string;
}

export interface ScheduleList {
  readonly timeZone: string;
  readonly schedules: readonly Schedule[];
  /** The Surfaces set up for the Owner, where a run may answer too. */
  readonly surfaces: readonly Surface[];
  /** Where a new schedule answers unless the Owner picks: their one Surface, else the web. */
  readonly defaultAnswersOn: AnswersOn;
  /** The routine model's name, e.g. "Haiku 5.5". */
  readonly routineModel: string;
  /** The models a schedule may be given; none while qbot runs on Ollama. */
  readonly models: readonly ModelOption[];
}

export interface ModelOption {
  readonly id: string;
  readonly label: string;
}

/** What the form's "Model" offers: the routine model ("" in the form), then each Claude model. */
export function modelChoices(list: Pick<ScheduleList, "models" | "routineModel"> | undefined): readonly ModelOption[] {
  if (list === undefined || list.models.length === 0) return [];
  return [{ id: "", label: `Routine model (now ${list.routineModel})` }, ...list.models];
}

/** What the Schedules form holds while the Owner fills it in. */
export interface ScheduleDraft {
  readonly text: string;
  readonly repeat: ScheduleRule["kind"];
  /** "08:00" */
  readonly time: string;
  /** For a one-off: "2026-12-24". */
  readonly date: string;
  /** For weekly. */
  readonly days: readonly Weekday[];
  /** For monthly: the day of the month, as typed. */
  readonly day: string;
  readonly skipFrom: string;
  readonly skipMatching: string;
  readonly answersOn: AnswersOn;
  /** A Claude model's id, or "" for the routine model. */
  readonly model: string;
}

export const EMPTY_SCHEDULE_DRAFT: ScheduleDraft = {
  text: "",
  repeat: "daily",
  time: "08:00",
  date: "",
  days: ["mon"],
  day: "1",
  skipFrom: "",
  skipMatching: "",
  answersOn: "web",
  model: "",
};

function rule(draft: ScheduleDraft): ScheduleRule {
  switch (draft.repeat) {
    case "once":
      return { kind: "once", date: draft.date, time: draft.time };
    case "daily":
    case "weekdays":
      return { kind: draft.repeat, time: draft.time };
    case "weekly":
      return { kind: "weekly", days: draft.days, time: draft.time };
    case "monthly":
      return { kind: "monthly", day: Number(draft.day), time: draft.time };
  }
}

/** What the form sends, to make a Schedule or to edit one: the server checks every field. */
export function scheduleBody(draft: ScheduleDraft): {
  text: string;
  rule: ScheduleRule;
  skipIf: SkipCheck | null;
  answersOn: AnswersOn;
  model: string | null;
} {
  const from = draft.skipFrom.trim();
  const matching = draft.skipMatching.trim();
  return {
    text: draft.text.trim(),
    rule: rule(draft),
    skipIf:
      from === "" && matching === ""
        ? null
        : { kind: "unread-mail", ...(from !== "" && { from }), ...(matching !== "" && { matching }) },
    answersOn: draft.answersOn,
    model: draft.model === "" ? null : draft.model,
  };
}

/** The form filled in with a Schedule's values, to edit it; fields its rule doesn't use stay as a new form has them. */
export function scheduleDraft(schedule: Schedule): ScheduleDraft {
  const { rule } = schedule;
  return {
    ...EMPTY_SCHEDULE_DRAFT,
    text: schedule.text,
    repeat: rule.kind,
    time: rule.time,
    ...(rule.kind === "once" && { date: rule.date }),
    ...(rule.kind === "weekly" && { days: rule.days }),
    ...(rule.kind === "monthly" && { day: String(rule.day) }),
    skipFrom: schedule.skipIf?.from ?? "",
    skipMatching: schedule.skipIf?.matching ?? "",
    answersOn: schedule.answersOn,
    model: schedule.model ?? "",
  };
}
