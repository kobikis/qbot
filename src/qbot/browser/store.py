"""What the Browser keeps in the database (ADR-0007):

- Settings → Browser's one switch: off until the Owner turns it on, with no list of allowed
  sites. Every Task's Browser tools read it on each call, Schedules' and Watches' too.
- Each Task's page actions, so it takes at most `MAX_STEPS` (opens and reads included), counted
  across its runs and a restart of the app, and forgotten when it ends (`task_end.py`).
- Each Browser call by its tool-call id, with what it answered (`Recorded`), so a resumed Task
  re-running the step under way gets that answer back; forgotten when the Task ends too.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from qbot.deps import timestamp

MAX_STEPS = 30


def enabled(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM browser_enabled").fetchone() is not None


def set_enabled(db: sqlite3.Connection, now: datetime, value: bool) -> None:
    if value:
        db.execute(
            "INSERT OR IGNORE INTO browser_enabled (id, since) VALUES (1, ?)", (timestamp(now),)
        )
    else:
        db.execute("DELETE FROM browser_enabled")


def steps_used(db: sqlite3.Connection, task_id: str) -> int:
    row = db.execute("SELECT COUNT(*) FROM browser_steps WHERE task_id = ?", (task_id,)).fetchone()
    return int(row[0])


def take_step(db: sqlite3.Connection, task_id: str, tool: str, now: datetime) -> bool:
    """Counts one page action for the Task; False, counting nothing, once it has had them all."""
    used = steps_used(db, task_id)
    if used >= MAX_STEPS:
        return False
    db.execute(
        "INSERT INTO browser_steps (task_id, step, tool, at) VALUES (?, ?, ?, ?)",
        (task_id, used + 1, tool, timestamp(now)),
    )
    return True


def forget_steps(db: sqlite3.Connection, task_id: str) -> None:
    db.execute("DELETE FROM browser_steps WHERE task_id = ?", (task_id,))


def had_page(db: sqlite3.Connection, task_id: str) -> bool:
    """Whether the Task ever opened a page (so a browser it no longer has was lost)."""
    found = db.execute(
        "SELECT 1 FROM browser_steps WHERE task_id = ? AND tool = 'open_page' LIMIT 1", (task_id,)
    ).fetchone()
    return found is not None


@dataclass(frozen=True)
class Recorded:
    """A call as it was made, and its answer: None while it is under way."""

    tool: str
    arguments: str
    answer: str | None
    refused: bool


def recorded(db: sqlite3.Connection, task_id: str, call_id: str) -> Recorded | None:
    row = db.execute(
        "SELECT tool, arguments, answer, refused FROM browser_calls "
        "WHERE task_id = ? AND call_id = ?",
        (task_id, call_id),
    ).fetchone()
    if row is None:
        return None
    return Recorded(tool=row[0], arguments=row[1], answer=row[2], refused=bool(row[3]))


def start_call(
    db: sqlite3.Connection, task_id: str, call_id: str, tool: str, arguments: str, now: datetime
) -> None:
    db.execute(
        "INSERT INTO browser_calls (task_id, call_id, tool, arguments, at) VALUES (?, ?, ?, ?, ?)",
        (task_id, call_id, tool, arguments, timestamp(now)),
    )


def end_call(
    db: sqlite3.Connection, task_id: str, call_id: str, answer: str, *, refused: bool
) -> None:
    db.execute(
        "UPDATE browser_calls SET answer = ?, refused = ? WHERE task_id = ? AND call_id = ?",
        (answer, int(refused), task_id, call_id),
    )


def drop_call(db: sqlite3.Connection, task_id: str, call_id: str) -> None:
    db.execute("DELETE FROM browser_calls WHERE task_id = ? AND call_id = ?", (task_id, call_id))


def forget_calls(db: sqlite3.Connection, task_id: str) -> None:
    db.execute("DELETE FROM browser_calls WHERE task_id = ?", (task_id,))
