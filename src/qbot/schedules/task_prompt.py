"""A Schedule's run is told that the Owner may not be there to approve a call, and what its
Schedule tracks (#261): how to track a value, and the last 14 values of each series as JSON data.
Any other Task is told nothing of it."""

import sqlite3

from qbot.schedules import service
from qbot.schedules.tracked import TRACKED_INSTRUCTIONS, tracked_prompt

# One tool's approval once held up a whole morning's run, when others could do the same without.
UNATTENDED = (
    "This is a scheduled run: the Owner may not be there, and a call that waits for their "
    "approval stops the whole run until they answer. When a tool that needs no approval can do "
    "the job, use it; if your search found none, search once more with other words. Call one "
    "that needs approval only when nothing else can do what the request asks, such as sending a "
    "mail it tells you to send."
)


def prompt_part(db: sqlite3.Connection, task_id: str) -> str | None:
    run = service.run_of(db, task_id)
    if run is None:
        return None
    return (
        f"{UNATTENDED}\n{TRACKED_INSTRUCTIONS}\n{tracked_prompt(service.tracked(db, run.schedule))}"
    )
