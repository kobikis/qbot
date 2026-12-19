"""The names of the files the Owner sent with a Task's message (qbot#12). The files themselves live
in memory only while the Task runs (`qbot.tasks.files`); their names are kept, for Memory."""

import json
import sqlite3


def record(db: sqlite3.Connection, task_id: str, names: list[str]) -> None:
    if names:
        db.execute(
            "INSERT OR REPLACE INTO task_file_names (task_id, names) VALUES (?, ?)",
            (task_id, json.dumps(names)),
        )


def file_names(db: sqlite3.Connection, task_id: str) -> list[str]:
    row = db.execute("SELECT names FROM task_file_names WHERE task_id = ?", (task_id,)).fetchone()
    return [] if row is None else list(json.loads(row[0]))
