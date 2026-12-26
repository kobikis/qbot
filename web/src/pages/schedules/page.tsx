import { CalendarClock, CircleAlert } from "lucide-react";
import { useCallback, useEffect, useId, useState, type FormEvent } from "react";
import { ChartView } from "@/components/chart";
import { Page } from "@/components/shell/page";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api, problem } from "@/lib/api";
import type { Chart } from "@/lib/chart";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import { textDirection } from "@/lib/text-direction";
import {
  answersOnChoices,
  EMPTY_SCHEDULE_DRAFT,
  modelChoices,
  scheduleBody,
  scheduleDraft,
  WEEKDAYS,
  type AnswersOn,
  type ModelOption,
  type Schedule,
  type ScheduleDraft,
  type ScheduleList,
  type ScheduleRule,
  type ScheduleStatus,
  type Surface,
  type TrackedSeries,
  type Weekday,
} from "./schedules";

/** How often the page reads the Schedules again, so a run that starts or ends shows. */
const REFRESH_MS = 3000;

const REPEATS: readonly { readonly value: ScheduleRule["kind"]; readonly label: string }[] = [
  { value: "once", label: "Once" },
  { value: "daily", label: "Every day" },
  { value: "weekdays", label: "Every weekday" },
  { value: "weekly", label: "Weekly, on some days" },
  { value: "monthly", label: "Monthly, on a date" },
];

const DAY_LABELS: Readonly<Record<Weekday, string>> = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };

const STATUS_WORDS: Readonly<Record<ScheduleStatus, string>> = {
  waiting: "Waiting for approval",
  active: "Active",
  paused: "Paused",
  finished: "Finished",
};

const SELECT_CLASSES =
  "h-[34px] w-full rounded-lg border border-border bg-background px-2.5 text-sm text-foreground outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50";

/** Sends a change to the server; says what went wrong in a toast. True when it went through. */
async function change(path: string, method = "POST", body?: unknown): Promise<boolean> {
  try {
    await api<unknown>(path, { method, body });
    return true;
  } catch (caught) {
    showToast({ kind: "error", title: "Couldn't change the schedule", description: problem(caught) });
    return false;
  }
}

/**
 * The Owner's Schedules: each with when it runs, its next run, its last result and the values it
 * tracks, to edit, pause, resume or delete; and the form to add one, active at once. One typed in
 * the chat (`schedule every monday 8:00 …`) shows here too, waiting for approval.
 */
export default function SchedulesPage() {
  const [list, setList] = useState<ScheduleList>();
  const [loadError, setLoadError] = useState<string>();
  const load = useCallback(async () => {
    try {
      setList(await api<ScheduleList>("/api/schedules"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  return (
    <Page title="Schedules" summary={list === undefined ? undefined : `Times in ${list.timeZone}`}>
      <div className="flex max-w-3xl flex-col gap-4">
        {loadError !== undefined && (
          <p role="alert" className="m-0 text-sm text-failed">
            Couldn&apos;t load the schedules: {loadError}
          </p>
        )}
        {list !== undefined &&
          (list.schedules.length === 0 ? (
            <p className="m-0 rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">
              No schedules yet. Add one below, or type <code className="font-mono text-xs">schedule every monday 8:00 …</code> in the chat.
            </p>
          ) : (
            <ul aria-label="Schedules" className="m-0 flex list-none flex-col gap-2 p-0">
              {list.schedules.map((schedule) => (
                <ScheduleRow key={schedule.number} schedule={schedule} surfaces={list.surfaces} models={modelChoices(list)} onChanged={load} />
              ))}
            </ul>
          ))}
        <ScheduleForm
          // Starts afresh on where the Owner's runs answer once the list says so.
          key={list?.defaultAnswersOn ?? "web"}
          label="New schedule"
          initial={{ ...EMPTY_SCHEDULE_DRAFT, answersOn: list?.defaultAnswersOn ?? "web" }}
          surfaces={list?.surfaces ?? []}
          models={modelChoices(list)}
          submitLabel="Add schedule"
          send={(draft) => api<Schedule>("/api/schedules", { body: scheduleBody(draft) })}
          onSaved={load}
          framed
        />
      </div>
    </Page>
  );
}

function ScheduleRow({
  schedule,
  surfaces,
  models,
  onChanged,
}: {
  schedule: Schedule;
  surfaces: readonly Surface[];
  models: readonly ModelOption[];
  onChanged: () => Promise<void>;
}) {
  const [confirming, setConfirming] = useState(false);
  const [editing, setEditing] = useState(false);
  const name = `schedule #${schedule.number}`;
  const path = `/api/schedules/${schedule.number}`;
  // One waiting for approval, or a one-off that ran, isn't edited.
  const editable = schedule.status === "active" || schedule.status === "paused";
  const act = async (verb: string) => {
    if (await change(`${path}/${verb}`)) await onChanged();
  };
  const remove = async () => {
    if (await change(path, "DELETE")) await onChanged();
  };

  return (
    <li
      aria-label={`Schedule #${schedule.number}`}
      className={cn(
        "flex flex-col gap-1.5 rounded-xl border border-border-subtle bg-card px-3.5 py-3 text-sm",
        schedule.status === "waiting" && "border-needs-you/40",
      )}
    >
      <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <CalendarClock aria-hidden className="size-3.5 text-primary" />
        <strong className="font-semibold text-foreground" data-testid="schedule-number">
          #{schedule.number}
        </strong>
        <span>· {STATUS_WORDS[schedule.status]}</span>
        {schedule.madeIn === "chat" && <span>· asked for in chat</span>}
        <span data-testid="schedule-answers">· {schedule.answersWhere}</span>
        {schedule.runsOn !== null && <span data-testid="schedule-model">· {schedule.runsOn}</span>}
      </span>
      {editing && editable ? (
        <ScheduleForm
          label={`Edit ${name}`}
          initial={scheduleDraft(schedule)}
          surfaces={surfaces}
          models={models}
          submitLabel="Save"
          send={(draft) => api<Schedule>(path, { method: "PUT", body: scheduleBody(draft) })}
          onSaved={async () => {
            setEditing(false);
            await onChanged();
          }}
          onCancel={() => setEditing(false)}
        />
      ) : (
        <>
          <p dir={textDirection(schedule.text)} className="m-0 leading-relaxed whitespace-pre-wrap">{schedule.text}</p>
          <p className="m-0 text-xs text-muted-foreground">{schedule.when}</p>
          <p className="m-0 text-xs text-muted-foreground" data-testid="schedule-runs">
            {schedule.nextRun} · {schedule.lastResult}
          </p>
        </>
      )}
      <TrackedValues schedule={schedule} onChanged={onChanged} />
      <div className={cn("flex flex-wrap items-center gap-2 pt-1", editing && editable && "hidden")}>
        {schedule.status === "waiting" && (
          <>
            <Button size="xs" aria-label={`Approve ${name}`} onClick={() => void act("approve")}>
              Approve
            </Button>
            <Button size="xs" variant="outline" aria-label={`Reject ${name}`} onClick={() => void act("reject")}>
              Reject
            </Button>
          </>
        )}
        {editable && (
          <Button size="xs" variant="outline" aria-label={`Edit ${name}`} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )}
        {schedule.status === "active" && (
          <Button size="xs" variant="outline" aria-label={`Pause ${name}`} onClick={() => void act("pause")}>
            Pause
          </Button>
        )}
        {schedule.status === "paused" && (
          <Button size="xs" variant="outline" aria-label={`Resume ${name}`} onClick={() => void act("resume")}>
            Resume
          </Button>
        )}
        {schedule.status !== "waiting" &&
          (confirming ? (
            <span role="group" aria-label={`Delete ${name}?`} className="flex items-center gap-2 text-xs">
              Delete it?
              <Button size="xs" variant="destructive" onClick={() => void remove()}>
                Delete
              </Button>
              <Button size="xs" variant="ghost" onClick={() => setConfirming(false)}>
                Keep
              </Button>
            </span>
          ) : (
            <Button size="xs" variant="ghost" aria-label={`Delete ${name}…`} onClick={() => setConfirming(true)}>
              Delete…
            </Button>
          ))}
      </div>
    </li>
  );
}

/** The values a Schedule's runs track, each with its latest value, a line chart once it has two
 * (qbot#84) and a table of its values, newest first; the Owner can delete one. */
function TrackedValues({ schedule, onChanged }: { schedule: Schedule; onChanged: () => Promise<void> }) {
  if (schedule.tracked.length === 0) return null;
  return (
    <section aria-label={`Tracked values of schedule #${schedule.number}`} className="flex flex-col gap-2 border-t border-border-subtle pt-2">
      <ul className="m-0 flex list-none flex-col gap-3 p-0">
        {schedule.tracked.map((series) => (
          <TrackedSeriesItem key={series.name} series={series} number={schedule.number} onChanged={onChanged} />
        ))}
      </ul>
    </section>
  );
}

function dayText(date: string): string {
  return new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" }).format(new Date(`${date}T00:00:00Z`));
}

function shortDay(date: string): string {
  return new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "numeric", month: "short" }).format(new Date(`${date}T00:00:00Z`));
}

/** A tracked value as a chart: one line, a point a run, oldest first. */
function trackedChart(series: TrackedSeries): Chart {
  return {
    title: series.name,
    kind: "line",
    unit: series.unit ?? "",
    labels: series.points.map((point) => shortDay(point.date)),
    series: [{ name: series.name, values: series.points.map((point) => point.value) }],
    source: "",
  };
}

function TrackedSeriesItem({ series, number, onChanged }: { series: TrackedSeries; number: number; onChanged: () => Promise<void> }) {
  const [confirming, setConfirming] = useState(false);
  const last = series.points.at(-1);
  const remove = async () => {
    if (await change(`/api/schedules/${number}/tracked/delete`, "POST", { name: series.name })) await onChanged();
  };

  return (
    <li className="flex flex-col gap-1.5" data-testid="tracked-series">
      <span className="flex flex-wrap items-baseline gap-x-2 text-xs">
        <strong className="font-semibold text-foreground">{series.name}</strong>
        {last !== undefined && <span className="text-muted-foreground tabular-nums">{last.text}</span>}
      </span>
      {series.points.length > 1 && <ChartView chart={trackedChart(series)} bare />}
      <details className="text-xs">
        <summary className="cursor-pointer text-muted-foreground">
          {series.points.length} {series.points.length === 1 ? "value" : "values"}
        </summary>
        <table className="mt-1 border-collapse tabular-nums">
          <caption className="sr-only">{series.name}</caption>
          <thead>
            <tr className="text-left text-muted-foreground">
              <th scope="col" className="pr-4 font-medium">
                Date
              </th>
              <th scope="col" className="font-medium">
                Value
              </th>
            </tr>
          </thead>
          <tbody>
            {[...series.points].reverse().map((point) => (
              <tr key={point.date}>
                <td className="pr-4">{dayText(point.date)}</td>
                <td>{point.text}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      {confirming ? (
        <span role="group" aria-label={`Delete the tracked value ${series.name}?`} className="flex items-center gap-2 text-xs">
          Delete it and its values?
          <Button size="xs" variant="destructive" onClick={() => void remove()}>
            Delete
          </Button>
          <Button size="xs" variant="ghost" onClick={() => setConfirming(false)}>
            Keep
          </Button>
        </span>
      ) : (
        <Button size="xs" variant="ghost" className="self-start" aria-label={`Delete the tracked value ${series.name}…`} onClick={() => setConfirming(true)}>
          Delete…
        </Button>
      )}
    </li>
  );
}

/**
 * The schedule form: New schedule's, and a schedule's own when it is edited, filled in with its
 * values. The server checks every field; what it refuses shows here, and the schedule stays as
 * it was.
 */
function ScheduleForm({
  label,
  initial,
  surfaces,
  models,
  submitLabel,
  send,
  onSaved,
  onCancel,
  framed = false,
}: {
  label: string;
  initial: ScheduleDraft;
  /** The Surfaces set up for the Owner, offered under "Answers on". */
  surfaces: readonly Surface[];
  /** What "Model" offers; nothing on Ollama, where the field is hidden. */
  models: readonly ModelOption[];
  submitLabel: string;
  send: (draft: ScheduleDraft) => Promise<Schedule>;
  onSaved: () => Promise<void>;
  onCancel?: () => void;
  /** A card of its own, as New schedule is; an edit sits in its schedule's card. */
  framed?: boolean;
}) {
  const [draft, setDraft] = useState<ScheduleDraft>(initial);
  const [error, setError] = useState<string>();
  const [sending, setSending] = useState(false);
  const edit = (changes: Partial<ScheduleDraft>) => setDraft((current) => ({ ...current, ...changes }));
  const ids = useId();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending) return;
    setSending(true);
    setError(undefined);
    try {
      await send(draft);
      if (onCancel === undefined) setDraft(initial);
      await onSaved();
    } catch (caught) {
      setError(problem(caught));
    } finally {
      setSending(false);
    }
  }

  const toggleDay = (day: Weekday, on: boolean) =>
    edit({ days: on ? WEEKDAYS.filter((candidate) => candidate === day || draft.days.includes(candidate)) : draft.days.filter((d) => d !== day) });

  return (
    <form onSubmit={submit} aria-label={label} className={cn("flex flex-col gap-2.5", framed && "rounded-xl border border-border-subtle bg-card px-3.5 py-3")}>
      {framed && <h2 className="m-0 text-sm font-semibold">{label}</h2>}
      <Label>
        Task
        <Textarea
          value={draft.text}
          onChange={(e) => edit({ text: e.target.value })}
          rows={2}
          placeholder="Summarise unread mail from my manager"
          className="resize-y text-sm"
        />
      </Label>
      <div className="grid grid-cols-2 gap-2">
        <Label>
          Repeat
          <select value={draft.repeat} onChange={(e) => edit({ repeat: e.target.value as ScheduleRule["kind"] })} className={SELECT_CLASSES}>
            {REPEATS.map((repeat) => (
              <option key={repeat.value} value={repeat.value}>
                {repeat.label}
              </option>
            ))}
          </select>
        </Label>
        <Label>
          Time
          <Input type="time" required value={draft.time} onChange={(e) => edit({ time: e.target.value })} />
        </Label>
      </div>
      {draft.repeat === "once" && (
        <Label>
          Date
          <Input type="date" required value={draft.date} onChange={(e) => edit({ date: e.target.value })} />
        </Label>
      )}
      {draft.repeat === "weekly" && (
        <fieldset className="m-0 flex flex-col gap-1.5 border-0 p-0">
          <legend className="mb-1.5 text-xs font-medium text-muted-foreground">Days</legend>
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            {WEEKDAYS.map((day) => (
              <Label key={day} className="flex-row items-center gap-1 font-normal text-foreground">
                <input type="checkbox" checked={draft.days.includes(day)} onChange={(e) => toggleDay(day, e.target.checked)} />
                {DAY_LABELS[day]}
              </Label>
            ))}
          </div>
        </fieldset>
      )}
      {draft.repeat === "monthly" && (
        <Label>
          Day of the month
          <Input type="number" min={1} max={31} required value={draft.day} onChange={(e) => edit({ day: e.target.value })} />
        </Label>
      )}
      <Label>
        Only if there&apos;s unread mail from
        <Input value={draft.skipFrom} onChange={(e) => edit({ skipFrom: e.target.value })} placeholder="optional, e.g. dana@example.com" />
      </Label>
      <Label>
        Only if there&apos;s unread mail matching
        <Input
          value={draft.skipMatching}
          onChange={(e) => edit({ skipMatching: e.target.value })}
          placeholder="optional, e.g. invoice"
          aria-describedby={`${ids}-skip`}
        />
      </Label>
      <p id={`${ids}-skip`} className="m-0 text-xs text-muted-foreground">
        With either, a free check of your mail runs first, and the run is skipped when there&apos;s nothing.
      </p>
      <Label>
        Answers on
        <select
          value={draft.answersOn}
          onChange={(e) => edit({ answersOn: e.target.value as AnswersOn })}
          className={SELECT_CLASSES}
          aria-describedby={`${ids}-answers`}
        >
          {answersOnChoices(surfaces, initial.answersOn).map((choice) => (
            <option key={choice.value} value={choice.value}>
              {choice.label}
            </option>
          ))}
        </select>
      </Label>
      <p id={`${ids}-answers`} className="m-0 text-xs text-muted-foreground">
        Each run&apos;s answer, and anything it asks you to approve, comes there as well as here.
        {surfaces.length === 0 && " Set up Slack or Telegram in Settings to get them there."}
      </p>
      {models.length > 0 && (
        <>
          <Label>
            Model
            <select value={draft.model} onChange={(e) => edit({ model: e.target.value })} className={SELECT_CLASSES} aria-describedby={`${ids}-model`}>
              {models.map((model) => (
                <option key={model.id} value={model.id}>
                  {model.label}
                </option>
              ))}
            </select>
          </Label>
          <p id={`${ids}-model`} className="m-0 text-xs text-muted-foreground">
            A stronger model follows long instructions better, and each run costs more.
          </p>
        </>
      )}
      {error !== undefined && (
        <p role="alert" className="m-0 flex items-center gap-1.5 text-sm text-failed">
          <CircleAlert aria-hidden className="size-4 shrink-0" />
          {error}
        </p>
      )}
      <div className="flex items-center gap-2">
        <Button type="submit" size="sm" disabled={sending}>
          {submitLabel}
        </Button>
        {onCancel && (
          <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}
