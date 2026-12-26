"""Schedules in the app's database: making, editing, pausing, resuming, deleting, approving, the
runs that fall due, and the values the runs track. Ported from software-factory's schedules.ts
(#71, #261, #269).

Only the Owner makes a Schedule: on the Schedules page (active at once) or with their own chat
words (`schedule every monday 8:00 …`), which wait for their approval. qbot may propose one in
those same words (`propose_schedule`, qbot#56), and it is made only once the Owner approves it in
the Inbox; nothing the model says or reads becomes a Schedule otherwise (ADR-0002). Each run is
an ordinary Task, started by the app's timer (`qbot.schedules.timer_jobs`), after an optional skip
check. A run missed while qbot was off runs
once at the next tick, marked late; it never runs again to catch up.
"""

import json
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from qbot.deps import timestamp
from qbot.inbox import store as inbox
from qbot.model.catalog import claude_label, claude_model_problem
from qbot.schedules.rules import (
    TEXT_LIMIT,
    Rule,
    ScheduleError,
    SkipCheck,
    check_rule,
    describe_rule,
    describe_skip_check,
    local_date,
    next_run,
    rule_json,
    schedule_key,
    skip_check,
    skip_check_json,
)
from qbot.schedules.tracked import (
    POINTS_KEPT,
    SERIES_LIMIT,
    VALUE_LIMIT,
    TrackedPoint,
    TrackedRefused,
    TrackedSeries,
    check_name,
    check_unit,
    tracked_line,
    tracked_value_text,
)
from qbot.surfaces import places

MAX_SCHEDULES = 50
LATE_AFTER = timedelta(seconds=60)
RESULT_SHOWN = 120

NO_SUCH_SCHEDULE = "There is no such schedule."
WAITS = "That schedule waits for your approval in the Inbox."
PAGE = "/schedules"
UNTIL_APPROVED = (
    "It never runs unless you approve it. Once approved, pause, edit or delete it on the "
    "Schedules page."
)
RAN = "That schedule was a one-off, and it has run."
PASSED = "That time has already passed."
# The run a tracked value imported from software-factory (qbot#22) stands for: no Task of qbot's.
IMPORTED_RUN = "imported"

type Status = Literal["waiting", "active", "paused", "finished"]
type MadeIn = Literal["page", "chat"]
type AnswersOn = Literal["web", "slack", "telegram"]
"""Where a Schedule's runs answer: on the web only, or also on a Surface (its `thread`)."""

ANSWERS_WHERE: dict[AnswersOn, str] = {
    "web": "answers on the web only",
    "slack": "answers on Slack",
    "telegram": "answers on Telegram",
}


class NoSuchSchedule(ScheduleError):
    def __init__(self) -> None:
        super().__init__(NO_SUCH_SCHEDULE)


def check_text(value: object) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if text == "":
        raise ScheduleError("A schedule needs the Task's text.")
    if len(text) > TEXT_LIMIT:
        raise ScheduleError(f"A schedule's text is at most {TEXT_LIMIT} characters.")
    return text


def check_model(model: str | None) -> str | None:
    problem = None if model is None else claude_model_problem(model)
    if problem is not None:
        raise ScheduleError(problem)
    return model


@dataclass(frozen=True)
class Schedule:
    number: int
    text: str
    rule: Rule
    time_zone: str
    skip_if: SkipCheck | None
    status: Status
    made_in: MadeIn
    thread: str | None
    thread_since: str | None
    created_at: str
    next_run_at: str | None
    last_run: dict[str, Any] | None
    # The Claude model the Owner picked for its runs; None: the routine model.
    model: str | None


def _schedule(row: sqlite3.Row) -> Schedule:
    skip = json.loads(row["skip_if"]) if row["skip_if"] else None
    return Schedule(
        number=row["number"],
        text=row["text"],
        rule=check_rule(json.loads(row["rule"])),
        time_zone=row["time_zone"],
        skip_if=skip_check(skip.get("from"), skip.get("matching")) if skip else None,
        status=row["status"],
        made_in=row["made_in"],
        thread=row["thread"],
        thread_since=row["thread_since"],
        created_at=row["created_at"],
        next_run_at=row["next_run_at"],
        last_run=json.loads(row["last_run"]) if row["last_run"] else None,
        model=row["model"],
    )


def get(db: sqlite3.Connection, number: int) -> Schedule:
    row = db.execute("SELECT * FROM schedules WHERE number = ?", (number,)).fetchone()
    if row is None:
        raise NoSuchSchedule
    return _schedule(row)


def all_schedules(db: sqlite3.Connection) -> list[Schedule]:
    return [_schedule(row) for row in db.execute("SELECT * FROM schedules ORDER BY number")]


def key_of(schedule: Schedule) -> str:
    return schedule_key(schedule.rule, schedule.text, schedule.skip_if, schedule.time_zone)


def same_as(db: sqlite3.Connection, key: str) -> Schedule | None:
    """The Schedule (waiting, active or paused) that is the same as `key` (`schedule_key`); a
    finished one-off is none."""
    return next((s for s in all_schedules(db) if s.status != "finished" and key_of(s) == key), None)


def _next_at(rule: Rule, now: datetime, time_zone: str, refusal: str = PASSED) -> str:
    at = next_run(rule, now, time_zone)
    if at is None:
        raise ScheduleError(refusal)
    return timestamp(at)


def create(
    db: sqlite3.Connection,
    now: datetime,
    time_zone: str,
    *,
    text: str,
    rule: Rule,
    skip_if: SkipCheck | None,
    made_in: MadeIn,
    thread: str | None = None,
    model: str | None = None,
) -> Schedule:
    """Made on the Schedules page: active at once. In chat: waiting for approval (`ask_for`, or
    qbot's own Proposal, `gateway_tools.py`).
    `thread` is where its runs answer besides the web: `"<surface>:<place>"`, say
    "telegram:<chat id>" or "slack:<channel and thread>"; each run from now on answers there.
    `model` is as `run_on` takes it."""
    count = db.execute("SELECT count(*) FROM schedules").fetchone()[0]
    if count >= MAX_SCHEDULES:
        raise ScheduleError(f"There are {MAX_SCHEDULES} schedules already. Delete one first.")
    next_at = _next_at(rule, now, time_zone)
    waiting = made_in == "chat"
    cursor = db.execute(
        "INSERT INTO schedules (text, rule, time_zone, skip_if, status, made_in, created_at, "
        "next_run_at, thread, thread_since, model) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            check_text(text),
            json.dumps(rule_json(rule)),
            time_zone,
            _skip_json(skip_if),
            "waiting" if waiting else "active",
            made_in,
            timestamp(now),
            None if waiting else next_at,
            thread,
            None if thread is None else timestamp(now),
            check_model(model),
        ),
    )
    return get(db, cursor.lastrowid or 0)


def ask_for(
    db: sqlite3.Connection,
    now: datetime,
    time_zone: str,
    *,
    text: str,
    rule: Rule,
    skip_if: SkipCheck | None,
    thread: str | None,
    private_thread: str | None,
) -> Schedule:
    """A Schedule the Owner asked for in chat: it waits for their approval, in the Inbox and at
    `private_thread` (`ChatCommandContext`)."""
    made = create(
        db, now, time_zone, text=text, rule=rule, skip_if=skip_if, made_in="chat", thread=thread
    )
    _propose(db, now, made, private_thread)
    return made


def _propose(
    db: sqlite3.Connection, now: datetime, schedule: Schedule, private_thread: str | None
) -> None:
    from qbot.schedules.inbox_kinds import SCHEDULE_KIND

    number = schedule.number
    inbox.open_app_proposal(
        db,
        SCHEDULE_KIND,
        ref=str(number),
        title=f"Schedule #{number}: {schedule.text}",
        detail="\n".join(
            [
                f"Runs: {schedule_when(schedule)}",
                f"Each run asks qbot: {schedule.text}",
                f"It {ANSWERS_WHERE[answers_on(schedule)]}.",
                "",
                UNTIL_APPROVED,
            ]
        ),
        see=inbox.SeeAlso(label=f"See schedule #{number} on the Schedules page", path=PAGE),
        now=timestamp(now),
        thread=private_thread,
    )


def propose_waiting(db: sqlite3.Connection, now: datetime) -> None:
    """Opens the Proposal of each waiting Schedule that has none: those asked for before a
    Schedule was a Proposal (qbot#153)."""
    for schedule in all_schedules(db):
        if schedule.status != "waiting":
            continue
        if inbox.waiting_app_proposal(db, "schedule", str(schedule.number)) is None:
            _propose(db, now, schedule, places.private_thread(db, schedule.thread))


def import_paused(
    db: sqlite3.Connection,
    *,
    text: str,
    rule: Rule,
    time_zone: str,
    skip_if: SkipCheck | None,
    created_at: str,
    last_run: dict[str, Any] | None,
    tracked: list[TrackedSeries],
) -> Schedule:
    """A Schedule brought in from software-factory (qbot#22): paused, so it never runs while
    software-factory's still does, with its last run and the values it tracks. The Owner resumes
    it on the Schedules page. Its runs answer in qbot's chat."""
    count = db.execute("SELECT count(*) FROM schedules").fetchone()[0]
    if count >= MAX_SCHEDULES:
        raise ScheduleError(f"There are {MAX_SCHEDULES} schedules already. Delete one first.")
    number = (
        db.execute(
            "INSERT INTO schedules (text, rule, time_zone, skip_if, status, made_in, created_at, "
            "last_run) VALUES (?, ?, ?, ?, 'paused', 'page', ?, ?)",
            (
                check_text(text),
                json.dumps(rule_json(rule)),
                time_zone,
                _skip_json(skip_if),
                created_at,
                None if last_run is None else json.dumps(last_run),
            ),
        ).lastrowid
        or 0
    )
    for series in tracked[:SERIES_LIMIT]:
        db.execute(
            "INSERT INTO tracked_series (schedule, name, unit) VALUES (?, ?, ?)",
            (number, check_name(series.name), check_unit(series.unit or "")),
        )
        db.executemany(
            "INSERT OR REPLACE INTO tracked_points (schedule, name, day, value, task_id) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (number, check_name(series.name), point.date, point.value, IMPORTED_RUN)
                for point in series.points[-POINTS_KEPT:]
            ],
        )
    return get(db, number)


def _skip_json(skip_if: SkipCheck | None) -> str | None:
    fields = skip_check_json(skip_if)
    return None if fields is None else json.dumps(fields)


def _editable(schedule: Schedule) -> None:
    if schedule.status == "waiting":
        raise ScheduleError(WAITS)
    if schedule.status == "finished":
        raise ScheduleError(RAN)


def edit(
    db: sqlite3.Connection,
    now: datetime,
    number: int,
    *,
    text: str,
    rule: Rule,
    skip_if: SkipCheck | None,
) -> Schedule:
    """The Owner's edit on the Schedules page (#269): the form's fields are replaced in place and
    the next run is worked out again from now. Its number, time zone, thread, tracked values and
    last run stay; a paused one stays paused. A run in flight finishes as it started."""
    schedule = get(db, number)
    _editable(schedule)
    checked = check_text(text)
    next_at = _next_at(rule, now, schedule.time_zone)
    db.execute(
        "UPDATE schedules SET text = ?, rule = ?, skip_if = ?, next_run_at = ? WHERE number = ?",
        (
            checked,
            json.dumps(rule_json(rule)),
            _skip_json(skip_if),
            next_at if schedule.status == "active" else None,
            number,
        ),
    )
    return get(db, number)


def answers_on(schedule: Schedule) -> AnswersOn:
    """The Surface its `thread` names, or the web when it has none."""
    return answers_on_thread(schedule.thread)


def answers_on_thread(thread: str | None) -> AnswersOn:
    """The Surface a Schedule's `thread` names, or the web for none."""
    return places.thread_surface(thread)


def answer_at(db: sqlite3.Connection, now: datetime, number: int, thread: str | None) -> Schedule:
    """The Owner chose on the Schedules page where its runs answer (qbot#43): `thread` as
    `create` takes it, or None for the web only. Only the runs that start from now on arrive
    there; a run in flight answers where it started."""
    schedule = get(db, number)
    _editable(schedule)
    if thread != schedule.thread:
        db.execute(
            "UPDATE schedules SET thread = ?, thread_since = ? WHERE number = ?",
            (thread, None if thread is None else timestamp(now), number),
        )
    return get(db, number)


def run_on(db: sqlite3.Connection, number: int, model: str | None) -> Schedule:
    """The Owner picked on the Schedules page which Claude model its runs use from now on, or
    None for the routine model. A run in flight stays on the model it started on."""
    _editable(get(db, number))
    db.execute("UPDATE schedules SET model = ? WHERE number = ?", (check_model(model), number))
    return get(db, number)


def pause(db: sqlite3.Connection, number: int) -> Schedule:
    schedule = get(db, number)
    _editable(schedule)
    db.execute(
        "UPDATE schedules SET status = 'paused', next_run_at = NULL WHERE number = ?", (number,)
    )
    return get(db, number)


def resume(db: sqlite3.Connection, now: datetime, number: int) -> Schedule:
    """From now on: what it would have run while paused is not caught up."""
    schedule = get(db, number)
    _editable(schedule)
    if schedule.status == "active":
        return schedule
    next_at = _next_at(
        schedule.rule,
        now,
        schedule.time_zone,
        "Its time passed while it was paused. Delete it, and schedule it again.",
    )
    db.execute(
        "UPDATE schedules SET status = 'active', next_run_at = ? WHERE number = ?",
        (next_at, number),
    )
    return get(db, number)


def delete(db: sqlite3.Connection, now: datetime, number: int) -> None:
    """Gone; one still waiting leaves the Inbox."""
    get(db, number)
    inbox.withdraw_app_proposals(db, "schedule", str(number), timestamp(now))
    db.execute("DELETE FROM schedules WHERE number = ?", (number,))


def _waiting(db: sqlite3.Connection, number: int) -> Schedule:
    schedule = get(db, number)
    if schedule.status != "waiting":
        raise ScheduleError("That schedule doesn't wait for your approval.")
    return schedule


def approve(db: sqlite3.Connection, now: datetime, number: int) -> Schedule:
    """The Owner approves a Schedule they asked for in chat: it runs from now on."""
    schedule = _waiting(db, number)
    next_at = _next_at(
        schedule.rule,
        now,
        schedule.time_zone,
        "Its time has already passed. Reject it, and schedule it again.",
    )
    db.execute(
        "UPDATE schedules SET status = 'active', next_run_at = ? WHERE number = ?",
        (next_at, number),
    )
    return get(db, number)


def decided(db: sqlite3.Connection, number: int, approved: bool, now: datetime) -> None:
    """The Owner's decision in the Inbox: approve has it run from now on, reject drops it. Raises
    `ScheduleError` for a one-off whose time has passed."""
    if approved:
        approve(db, now, number)
    else:
        db.execute("DELETE FROM schedules WHERE number = ? AND status = 'waiting'", (number,))


# --- Runs ---


@dataclass(frozen=True)
class DueRun:
    number: int
    text: str
    skip_if: SkipCheck | None
    time_zone: str
    at: datetime
    late: bool
    model: str | None


def take_due(db: sqlite3.Connection, now: datetime) -> list[DueRun]:
    """The runs due now. Each Schedule's next run is set before its run starts, so nothing runs
    twice, and a missed run never runs again."""
    due: list[DueRun] = []
    for schedule in all_schedules(db):
        if schedule.status != "active" or schedule.next_run_at is None:
            continue
        due_at = datetime.fromisoformat(schedule.next_run_at)
        if due_at > now:
            continue
        following = next_run(schedule.rule, now, schedule.time_zone)
        db.execute(
            "UPDATE schedules SET status = ?, next_run_at = ? WHERE number = ?",
            (
                "active" if following else "finished",
                timestamp(following) if following else None,
                schedule.number,
            ),
        )
        due.append(
            DueRun(
                number=schedule.number,
                text=schedule.text,
                skip_if=schedule.skip_if,
                time_zone=schedule.time_zone,
                at=now,
                late=now - due_at > LATE_AFTER,
                model=schedule.model,
            )
        )
    return due


def exists(db: sqlite3.Connection, number: int) -> bool:
    return db.execute("SELECT 1 FROM schedules WHERE number = ?", (number,)).fetchone() is not None


def skip_reason(check: SkipCheck) -> str:
    sender = f" from {check.sender}" if check.sender is not None else ""
    matching = f' matching "{check.matching}"' if check.matching is not None else ""
    return f"No unread mail{sender}{matching}."


def record_skipped(db: sqlite3.Connection, run: DueRun, reason: str) -> None:
    last = {"at": timestamp(run.at), "outcome": "skipped", "reason": reason}
    db.execute("UPDATE schedules SET last_run = ? WHERE number = ?", (json.dumps(last), run.number))


def record_ran(db: sqlite3.Connection, run: DueRun, task_id: str) -> None:
    """The run started Task `task_id`: its tracked values count from the run's day."""
    last = {"at": timestamp(run.at), "outcome": "ran", "taskId": task_id, "late": run.late}
    db.execute("UPDATE schedules SET last_run = ? WHERE number = ?", (json.dumps(last), run.number))
    db.execute(
        "INSERT INTO schedule_runs (task_id, schedule, at, day, late) VALUES (?, ?, ?, ?, ?)",
        (
            task_id,
            run.number,
            timestamp(run.at),
            local_date(run.at, run.time_zone).isoformat(),
            int(run.late),
        ),
    )


def replaced_words(number: int) -> str:
    """Why a run that still waited for the Owner when the next one started ended (qbot#44)."""
    return (
        f"Schedule #{number}'s next run started while this one still waited for your approval, "
        "so this one stopped, and what it asked was rejected."
    )


def waiting_runs(db: sqlite3.Connection, number: int) -> list[str]:
    """The Schedule's runs still waiting for the Owner's decisions, oldest first."""
    rows = db.execute(
        "SELECT r.task_id FROM schedule_runs r JOIN tasks t ON t.id = r.task_id "
        "WHERE r.schedule = ? AND t.status = 'working' AND t.paused_at IS NOT NULL "
        "ORDER BY r.at",
        (number,),
    ).fetchall()
    return [row["task_id"] for row in rows]


@dataclass(frozen=True)
class RunOf:
    """The Schedule a Task is a run of, and the day it ran."""

    schedule: int
    day: str


def run_of(db: sqlite3.Connection, task_id: str) -> RunOf | None:
    row = db.execute(
        "SELECT schedule, day FROM schedule_runs WHERE task_id = ?", (task_id,)
    ).fetchone()
    return None if row is None else RunOf(row["schedule"], row["day"])


# --- Tracked values ---


def tracked(db: sqlite3.Connection, number: int) -> list[TrackedSeries]:
    """The values a Schedule's runs track, each with its points oldest first, in the order they
    were first tracked."""
    series: list[TrackedSeries] = []
    for row in db.execute(
        "SELECT name, unit FROM tracked_series WHERE schedule = ? ORDER BY rowid", (number,)
    ).fetchall():
        points = db.execute(
            "SELECT day, value FROM tracked_points WHERE schedule = ? AND name = ? ORDER BY day",
            (number, row["name"]),
        ).fetchall()
        series.append(
            TrackedSeries(
                row["name"], row["unit"], tuple(TrackedPoint(p["day"], p["value"]) for p in points)
            )
        )
    return series


NOT_A_RUN = "track_value works only in a run of one of the Owner's Schedules. Nothing was tracked."


@dataclass(frozen=True)
class Tracked:
    line: str | None
    """qbot's line for under the answer; None when this run had already tracked it."""


def track(db: sqlite3.Connection, task_id: str, name: str, unit: str, value: float) -> Tracked:
    """A value the model tracked in a scheduled run, kept with the run's day (replacing one
    already on that day). Safe to run twice."""
    run = run_of(db, task_id)
    if run is None:
        raise TrackedRefused(NOT_A_RUN)
    if not exists(db, run.schedule):
        raise TrackedRefused("That Schedule has been deleted, so nothing was tracked.")
    checked_name, checked_unit = check_name(name), check_unit(unit)
    if not math.isfinite(value) or abs(value) > VALUE_LIMIT:
        raise TrackedRefused("A tracked value must be a plain number.")
    taken = db.execute(
        "SELECT value FROM tracked_points WHERE schedule = ? AND name = ? AND task_id = ?",
        (run.schedule, checked_name, task_id),
    ).fetchone()
    if taken is not None:
        # The same call again (a resumed run re-runs its last step) changes nothing.
        if taken["value"] == value:
            return Tracked(line=None)
        raise TrackedRefused("That name was already tracked in this run.")
    known = db.execute(
        "SELECT 1 FROM tracked_series WHERE schedule = ? AND name = ?", (run.schedule, checked_name)
    ).fetchone()
    if known is None:
        count = db.execute(
            "SELECT count(*) FROM tracked_series WHERE schedule = ?", (run.schedule,)
        ).fetchone()[0]
        if count >= SERIES_LIMIT:
            raise TrackedRefused(
                f"This Schedule already tracks {SERIES_LIMIT} values: track one of those names."
            )
        db.execute(
            "INSERT INTO tracked_series (schedule, name, unit) VALUES (?, ?, ?)",
            (run.schedule, checked_name, checked_unit),
        )
    else:
        db.execute(
            "UPDATE tracked_series SET unit = ? WHERE schedule = ? AND name = ?",
            (checked_unit, run.schedule, checked_name),
        )
    db.execute(
        "INSERT OR REPLACE INTO tracked_points (schedule, name, day, value, task_id) "
        "VALUES (?, ?, ?, ?, ?)",
        (run.schedule, checked_name, run.day, value, task_id),
    )
    db.execute(
        "DELETE FROM tracked_points WHERE schedule = ? AND name = ? AND day NOT IN "
        "(SELECT day FROM tracked_points WHERE schedule = ? AND name = ? "
        "ORDER BY day DESC LIMIT ?)",
        (run.schedule, checked_name, run.schedule, checked_name, POINTS_KEPT),
    )
    [series] = [one for one in tracked(db, run.schedule) if one.name == checked_name]
    return Tracked(line=tracked_line(series, run.day))


def delete_tracked(db: sqlite3.Connection, number: int, name: str) -> Schedule:
    """The Owner deletes one value a Schedule tracks, with its points."""
    schedule = get(db, number)
    deleted = db.execute(
        "DELETE FROM tracked_series WHERE schedule = ? AND name = ?", (number, name)
    ).rowcount
    if deleted == 0:
        raise ScheduleError("That schedule tracks no such value.")
    return schedule


# --- How a Schedule reads ---

_WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def schedule_time(iso: str, time_zone: str) -> str:
    """ "Fri 4 Dec, 08:00", in the Schedule's time zone."""
    at = datetime.fromisoformat(iso).astimezone(ZoneInfo(time_zone))
    return f"{_WEEKDAY_NAMES[at.weekday()]} {at.day} {_MONTH_NAMES[at.month - 1]}, {at:%H:%M}"


def schedule_when(schedule: Schedule) -> str:
    """ "every day at 08:00 (Asia/Jerusalem), only if there's unread mail from …" """
    when = f"{describe_rule(schedule.rule)} ({schedule.time_zone})"
    return f"{when}, {describe_skip_check(schedule.skip_if)}" if schedule.skip_if else when


def schedule_next_run(schedule: Schedule) -> str:
    """When the Schedule runs next, or why it doesn't."""
    match schedule.status:
        case "waiting":
            return "Waits for your approval"
        case "paused":
            return "Paused"
        case "finished":
            return "Finished: it was a one-off"
        case "active":
            if schedule.next_run_at is None:
                return "Not scheduled"
            return f"Next run {schedule_time(schedule.next_run_at, schedule.time_zone)}"


def _clip(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= RESULT_SHOWN else line[: RESULT_SHOWN - 1] + "…"


def schedule_last_result(db: sqlite3.Connection, schedule: Schedule) -> str:
    """What the last run came to: skipped and why, or its Task's answer, failure or progress."""
    run = schedule.last_run
    if run is None:
        return "Hasn't run yet"
    at = schedule_time(run["at"], schedule.time_zone)
    if run["outcome"] == "skipped":
        return f"Skipped {at}: {run.get('reason') or 'nothing to do.'}"
    ran = f"Ran{' late' if run.get('late') else ''} {at}"
    task = db.execute(
        "SELECT status, answer, failure, paused_at FROM tasks WHERE id = ?", (run.get("taskId"),)
    ).fetchone()
    if task is None:
        return ran
    match task["status"]:
        case "done":
            return f"{ran}: {_clip(task['answer'] or '')}"
        case "failed":
            return f"{ran}: failed: {_clip(task['failure'] or '')}"
        case _ if task["paused_at"] is not None:
            return f"{ran}: waits for your approval in the Inbox"
        case _:
            return f"{ran}: working…"


class LastRunView(BaseModel):
    at: str
    outcome: Literal["ran", "skipped"]
    taskId: str | None = None
    late: bool = False
    reason: str | None = None


class TrackedPointView(BaseModel):
    date: str
    value: float
    text: str


class TrackedSeriesView(BaseModel):
    name: str
    unit: str | None
    points: list[TrackedPointView]


class ScheduleView(BaseModel):
    number: int
    text: str
    rule: dict[str, Any]
    timeZone: str
    skipIf: dict[str, str] | None
    status: Status
    madeIn: MadeIn
    answersOn: AnswersOn
    answersWhere: str
    model: str | None
    # "runs on Sonnet 5.6", for one the Owner picked a model for.
    runsOn: str | None
    createdAt: str
    nextRunAt: str | None
    lastRun: LastRunView | None
    tracked: list[TrackedSeriesView]
    when: str
    nextRun: str
    lastResult: str


def view(db: sqlite3.Connection, schedule: Schedule) -> ScheduleView:
    return ScheduleView(
        number=schedule.number,
        text=schedule.text,
        rule=rule_json(schedule.rule),
        timeZone=schedule.time_zone,
        skipIf=skip_check_json(schedule.skip_if),
        status=schedule.status,
        madeIn=schedule.made_in,
        answersOn=answers_on(schedule),
        answersWhere=ANSWERS_WHERE[answers_on(schedule)],
        model=schedule.model,
        runsOn=None if schedule.model is None else f"runs on {claude_label(schedule.model)}",
        createdAt=schedule.created_at,
        nextRunAt=schedule.next_run_at,
        lastRun=None if schedule.last_run is None else LastRunView(**schedule.last_run),
        tracked=[
            TrackedSeriesView(
                name=series.name,
                unit=series.unit,
                points=[
                    TrackedPointView(
                        date=p.date, value=p.value, text=tracked_value_text(p.value, series.unit)
                    )
                    for p in series.points
                ],
            )
            for series in tracked(db, schedule.number)
        ],
        when=schedule_when(schedule),
        nextRun=schedule_next_run(schedule),
        lastResult=schedule_last_result(db, schedule),
    )


def views(db: sqlite3.Connection) -> list[ScheduleView]:
    return [view(db, schedule) for schedule in all_schedules(db)]


def listed(db: sqlite3.Connection) -> str:
    """Every Schedule, a line each, as a chat reply shows them."""
    schedules = all_schedules(db)
    if not schedules:
        return (
            "No schedules yet. Add one on the Schedules page, or say "
            "`schedule every monday 8:00 …`."
        )
    return "\n".join(
        f"#{s.number} · {s.status.capitalize()} · {schedule_when(s)}: {_clip(s.text)} · "
        f"{schedule_next_run(s)} · {schedule_last_result(db, s)}"
        for s in schedules
    )
