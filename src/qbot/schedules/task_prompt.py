"""A Schedule's run is told what its Schedule tracks (#261): how to track a value, and the last
14 values of each series as JSON data. Any other Task is told nothing of it."""

import sqlite3

from qbot.schedules import service
from qbot.schedules.tracked import TRACKED_INSTRUCTIONS, tracked_prompt


def prompt_part(db: sqlite3.Connection, task_id: str) -> str | None:
    run = service.run_of(db, task_id)
    if run is None:
        return None
    return f"{TRACKED_INSTRUCTIONS}\n{tracked_prompt(service.tracked(db, run.schedule))}"
