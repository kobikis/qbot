"""Where a Task asked on a Surface answers, and which Conversation a message there continues.

A `place` is the Surface's own string for where to send (Slack: a channel and maybe a thread, as
JSON; Telegram: a chat). A thread `key` is the Surface's own string for a thread or message a
reply may continue (Slack: `channel:thread_ts`; Telegram: `chat:message_id`).

A Schedule asked for on a Surface, or set on the Schedules page to answer there, keeps where in
its `thread` column as `"<surface>:<place>"` (`schedule_thread`); each run that starts once it
answers there (`thread_since`) then answers there too (`adopt_schedule_runs`). So does a Watch.
Only this module builds and reads such a thread (`schedule_thread`, `thread_place`).
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from qbot.deps import timestamp
from qbot.surfaces import owners
from qbot.surfaces.owners import Surface

type TaskKind = Literal["asked", "schedule", "draft"]
"""Why a Task answers on a Surface: the Owner asked, it runs on qbot's own clock (a Schedule's run,
a Watch's firing), or it drafts a Skill."""


def record_task(
    db: sqlite3.Connection,
    surface: Surface,
    task_id: str,
    place: str,
    now: datetime,
    kind: TaskKind = "asked",
) -> None:
    """The Task answers at `place` on `surface`."""
    db.execute(
        "INSERT OR IGNORE INTO surface_tasks (task_id, surface, place, created_at, kind) "
        "VALUES (?, ?, ?, ?, ?)",
        (task_id, surface, place, timestamp(now), kind),
    )


def schedule_thread(surface: Surface, place: str) -> str:
    """What a Schedule asked for on a Surface keeps in its `thread` column."""
    return f"{surface}:{place}"


def thread_place(thread: str | None) -> tuple[Surface, str] | None:
    """The Surface and the place there that a thread names; None for the web only."""
    surface, _, place = (thread or "").partition(":")
    if surface == "slack" and place:
        return "slack", place
    if surface == "telegram" and place.lstrip("-").isdigit():
        return "telegram", place
    return None


def thread_surface(thread: str | None) -> Literal["web", "slack", "telegram"]:
    """The Surface a thread names, or the web."""
    found = thread_place(thread)
    return "web" if found is None else found[0]


def answers_there(db: sqlite3.Connection, thread: str | None, task_id: str, now: datetime) -> None:
    """A Task qbot starts on its own clock answers where `thread` says, if not only on the web."""
    found = thread_place(thread)
    if found is not None:
        record_task(db, found[0], task_id, found[1], now, "schedule")


@dataclass(frozen=True)
class StartedRun:
    task_id: str
    place: str
    schedule: int
    text: str
    late: bool


def adopt_schedule_runs(
    db: sqlite3.Connection, surface: Surface, now: datetime, *, only: str | None = None
) -> list[StartedRun]:
    """Every run of a Schedule that answers on `surface` answers at its place there: the runs
    since it was set to answer there, never the ones before. Returns the runs new to it. `only`:
    just those of Schedules that answer at this one place."""
    prefix = f"{surface}:"
    rows = db.execute(
        "SELECT r.task_id, r.schedule, r.late, s.text, s.thread FROM schedule_runs r "
        "JOIN schedules s ON s.number = r.schedule JOIN tasks t ON t.id = r.task_id "
        "WHERE substr(s.thread, 1, ?) = ? AND (? IS NULL OR s.thread = ? || ?) "
        "AND (s.thread_since IS NULL OR r.at > s.thread_since) "
        "AND NOT EXISTS (SELECT 1 FROM surface_tasks a WHERE a.task_id = r.task_id) "
        "ORDER BY r.at",
        (len(prefix), prefix, only, prefix, only),
    ).fetchall()
    runs: list[StartedRun] = []
    for row in rows:
        place = row["thread"][len(prefix) :]
        record_task(db, surface, row["task_id"], place, now, "schedule")
        runs.append(
            StartedRun(row["task_id"], place, row["schedule"], row["text"], bool(row["late"]))
        )
    return runs


def conversation_for(db: sqlite3.Connection, surface: Surface, key: str) -> str | None:
    """The Conversation a message in thread `key` continues, if that thread has one."""
    row = db.execute(
        "SELECT t.conversation_id FROM surface_threads t "
        "JOIN conversations c ON c.id = t.conversation_id WHERE t.surface = ? AND t.key = ?",
        (surface, key),
    ).fetchone()
    return None if row is None else row["conversation_id"]


def remember_thread(
    db: sqlite3.Connection, surface: Surface, key: str, conversation_id: str, now: datetime
) -> None:
    """A message in thread `key` continues `conversation_id` from now on."""
    db.execute(
        "INSERT INTO surface_threads (surface, key, conversation_id, updated_at) "
        "VALUES (?, ?, ?, ?) ON CONFLICT (surface, key) DO UPDATE SET "
        "conversation_id = excluded.conversation_id, updated_at = excluded.updated_at",
        (surface, key, conversation_id, timestamp(now)),
    )


def task_thread(db: sqlite3.Connection, task_id: str) -> str | None:
    """Where the Task answers besides the web, as a Schedule keeps it (`schedule_thread`): a run
    of a Schedule where that Schedule answers, a Task asked on Telegram in that chat, one asked on
    Slack in the thread it was asked in; None for the web only. A Schedule or Watch qbot proposed
    in a Task answers there once approved, as the Owner's own asked for there would."""
    run = db.execute(
        "SELECT s.thread FROM schedule_runs r JOIN schedules s ON s.number = r.schedule "
        "WHERE r.task_id = ? AND (s.thread_since IS NULL OR r.at > s.thread_since)",
        (task_id,),
    ).fetchone()
    if run is not None:
        return run["thread"]
    row = db.execute(
        "SELECT surface, place FROM surface_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    if row is None:
        return None
    place = slack_schedule_place(row["place"]) if row["surface"] == "slack" else row["place"]
    return schedule_thread(row["surface"], place)


def private_thread(db: sqlite3.Connection, thread: str | None) -> str | None:
    """Where only the Owner reads, on the Surface `thread` names: the thread itself, or for a
    Slack channel, where others read too, the Owner's DM."""
    found = thread_place(thread)
    if found is None or found[0] != "slack" or _slack_channel(found[1]).startswith("D"):
        return thread
    owner = owners.owner(db, "slack")
    return None if owner is None else schedule_thread("slack", _slack_place(owner))


def slack_schedule_place(place: str) -> str:
    """Where a Schedule asked for at a Slack place answers: a DM's (a channel id starting "D") runs
    each arrive as a new message at its top level; a channel's keep the thread it was asked in."""
    channel = _slack_channel(place)
    return _slack_place(channel) if channel.startswith("D") else place


def _slack_channel(place: str) -> str:
    """The channel a Slack place (`qbot.slack.surface.Where.place`) is in; "" if it isn't one."""
    try:
        fields: object = json.loads(place)
    except ValueError:
        return ""
    channel = cast(dict[str, object], fields).get("channel") if isinstance(fields, dict) else None
    return channel if isinstance(channel, str) else ""


def _slack_place(channel: str) -> str:
    """The top level of a channel or DM."""
    return json.dumps({"channel": channel}, separators=(",", ":"))
