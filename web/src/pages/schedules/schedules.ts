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

export interface Schedule {
  readonly number: number;
  readonly text: string;
  readonly rule: ScheduleRule;
  readonly timeZone: string;
  readonly skipIf: SkipCheck | null;
  readonly status: ScheduleStatus;
  readonly madeIn: "page" | "chat";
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
export function scheduleBody(draft: ScheduleDraft): { text: string; rule: ScheduleRule; skipIf: SkipCheck | null } {
  const from = draft.skipFrom.trim();
  const matching = draft.skipMatching.trim();
  return {
    text: draft.text.trim(),
    rule: rule(draft),
    skipIf:
      from === "" && matching === ""
        ? null
        : { kind: "unread-mail", ...(from !== "" && { from }), ...(matching !== "" && { matching }) },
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
  };
}
