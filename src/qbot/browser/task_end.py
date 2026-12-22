"""When a Task ends, done or failed, the Browser forgets its page actions and its recorded calls
(its browser itself is discarded by `qbot.browser.service`, which follows the Task)."""

import sqlite3
from datetime import datetime

from qbot.browser.store import forget_calls, forget_steps
from qbot.tasks.ended import EndedStatus


def task_ended(db: sqlite3.Connection, now: datetime, task_id: str, status: EndedStatus) -> None:
    forget_steps(db, task_id)
    forget_calls(db, task_id)
