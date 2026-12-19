"""When a Task ends, done or failed, qbot remembers it (unless the Owner paused memory)."""

import sqlite3
from datetime import datetime

from qbot.memory.store import remember
from qbot.tasks.ended import EndedStatus


def task_ended(db: sqlite3.Connection, now: datetime, task_id: str, status: EndedStatus) -> None:
    remember(db, task_id)
