"""When a Schedule's run answers, it may offer to save the Schedule's request as a Skill."""

import sqlite3
from datetime import datetime

from qbot.skills.proposals import suggest_after_run
from qbot.tasks.ended import EndedStatus


def task_ended(db: sqlite3.Connection, now: datetime, task_id: str, status: EndedStatus) -> None:
    if status == "done":
        suggest_after_run(db, now, task_id)
