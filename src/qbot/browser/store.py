"""What the Browser keeps in the database (ADR-0007):

- Settings → Browser's one switch: off until the Owner turns it on, with no list of allowed
  sites. Every Task's Browser tools read it on each call, Schedules' and Watches' too.
- Each Task's page actions, so it takes at most `MAX_STEPS` (opens and reads included), counted
  across its runs and a restart of the app, and forgotten when it ends (`task_end.py`).
"""

import sqlite3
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
