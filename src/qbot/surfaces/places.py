"""Where a Task asked on a Surface answers, and which Conversation a message there continues.

A `place` is the Surface's own string for where to send (Slack: a channel and maybe a thread, as
JSON; Telegram: a chat). A thread `key` is the Surface's own string for a thread or message a
reply may continue (Slack: `channel:thread_ts`; Telegram: `chat:message_id`).

A Schedule asked for on a Surface, or set on the Schedules page to answer there, keeps where in
its `thread` column as `"<surface>:<place>"` (`schedule_thread`); each run that starts once it
answers there (`thread_since`) then answers there too (`adopt_schedule_runs`).
"""

import json
import sqlite3
from datetime import datetime
from typing import cast

from qbot.deps import timestamp
from qbot.surfaces.owners import Surface


def record_task(
    db: sqlite3.Connection, surface: Surface, task_id: str, place: str, now: datetime
) -> None:
    """The Task answers at `place` on `surface`."""
    db.execute(
        "INSERT OR IGNORE INTO surface_tasks (task_id, surface, place, created_at) "
        "VALUES (?, ?, ?, ?)",
        (task_id, surface, place, timestamp(now)),
    )


def place_of(db: sqlite3.Connection, surface: Surface, task_id: str) -> str | None:
    row = db.execute(
        "SELECT place FROM surface_tasks WHERE task_id = ? AND surface = ?", (task_id, surface)
    ).fetchone()
    return None if row is None else row["place"]


def schedule_thread(surface: Surface, place: str) -> str:
    """What a Schedule asked for on a Surface keeps in its `thread` column."""
    return f"{surface}:{place}"


def adopt_schedule_runs(db: sqlite3.Connection, surface: Surface) -> None:
    """Every run of a Schedule that answers on `surface` answers at its place there: the runs
    since it was set to answer there, never the ones before."""
    prefix = f"{surface}:"
    db.execute(
        "INSERT OR IGNORE INTO surface_tasks (task_id, surface, place, created_at) "
        "SELECT r.task_id, ?, substr(s.thread, ?), r.at FROM schedule_runs r "
        "JOIN schedules s ON s.number = r.schedule JOIN tasks t ON t.id = r.task_id "
        "WHERE substr(s.thread, 1, ?) = ? "
        "AND (s.thread_since IS NULL OR r.at > s.thread_since)",
        (surface, len(prefix) + 1, len(prefix), prefix),
    )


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
    chat = db.execute("SELECT chat_id FROM telegram_tasks WHERE task_id = ?", (task_id,)).fetchone()
    if chat is not None:
        return schedule_thread("telegram", str(chat["chat_id"]))
    slack = place_of(db, "slack", task_id)
    if slack is None:
        return None
    return schedule_thread("slack", _slack_schedule_place(slack))


def _slack_schedule_place(place: str) -> str:
    """Where a Schedule asked for at a Slack Task's place answers, as the Slack surface's own
    `_schedule_place`: a DM's (a channel id starting "D") at its top level, a channel's in the
    thread it was asked in."""
    try:
        fields: object = json.loads(place)
    except ValueError:
        return place
    channel = cast(dict[str, object], fields).get("channel") if isinstance(fields, dict) else None
    if isinstance(channel, str) and channel.startswith("D"):
        return json.dumps({"channel": channel}, separators=(",", ":"))
    return place
