"""Which Tasks read external content: words that may come from mail, a web page or another
outside source, so a manipulated message could be speaking through them (ADR-0004).

A gateway tool that hands the model such words calls `mark(ctx.db, ctx.task_id, source)` before
it returns them (a List holding items the agent added is one, qbot#10). The mark is kept in the
database, so a Task resumed after the agent stopped keeps it. Memory (#12) reads it with
`has_read` to mark what it remembers of the Task as from external content.
"""

import sqlite3
from datetime import datetime

from qbot.deps import timestamp


def mark(db: sqlite3.Connection, task_id: str, source: str, now: datetime) -> None:
    """The Task read external content (`source`: what, in a few words). The first source stays."""
    db.execute(
        "INSERT OR IGNORE INTO task_external_reads (task_id, source, at) VALUES (?, ?, ?)",
        (task_id, source, timestamp(now)),
    )


def has_read(db: sqlite3.Connection, task_id: str) -> bool:
    row = db.execute("SELECT 1 FROM task_external_reads WHERE task_id = ?", (task_id,)).fetchone()
    return row is not None
