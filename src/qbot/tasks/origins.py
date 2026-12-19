"""Where each Task came from (the Owner, a Schedule or a Watch), and the Claude model the Owner
named for it, if any (qbot#37): what `qbot.model.task` chooses its model from when its first run
starts. Written when the Task is asked, so a message queued behind its Conversation's Task keeps
them. A Task with no row (from before this) is the Owner's, with no model named."""

import sqlite3
from dataclasses import dataclass

from qbot.model.routing import Origin


@dataclass(frozen=True)
class TaskOrigin:
    origin: Origin
    named: str | None


def record(db: sqlite3.Connection, task_id: str, origin: Origin, named: str | None) -> None:
    db.execute(
        "INSERT INTO task_origins (task_id, origin, model) VALUES (?, ?, ?)",
        (task_id, origin, named),
    )


def of_task(db: sqlite3.Connection, task_id: str) -> TaskOrigin:
    row = db.execute(
        "SELECT origin, model FROM task_origins WHERE task_id = ?", (task_id,)
    ).fetchone()
    if row is None:
        return TaskOrigin(origin="owner", named=None)
    return TaskOrigin(origin=row["origin"], named=row["model"])
