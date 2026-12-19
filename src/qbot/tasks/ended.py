"""What areas do when a Task ends (done or failed), without editing a shared list.

**To add one** (e.g. a Schedule's suggestion to save its request as a Skill), write
`src/qbot/<area>/task_end.py` exporting `task_ended(db, now, task_id, status)`. `TaskService`
calls every area's, in one transaction, right after the Task's end is saved, on the event loop:
keep it quick. A hook that fails is logged and the others still run; the Task's end stands.
"""

import importlib
import logging
import pkgutil
import sqlite3
from collections.abc import Callable
from datetime import datetime
from functools import cache
from importlib.util import find_spec
from typing import Literal

from qbot.db import Database

log = logging.getLogger("qbot.tasks")

type EndedStatus = Literal["done", "failed"]
type TaskEnded = Callable[[sqlite3.Connection, datetime, str, EndedStatus], None]


@cache
def _hooks() -> list[TaskEnded]:
    import qbot

    hooks: list[TaskEnded] = []
    for module in sorted(pkgutil.iter_modules(qbot.__path__), key=lambda m: m.name):
        name = f"qbot.{module.name}.task_end"
        if module.ispkg and find_spec(name) is not None:
            hooks.append(importlib.import_module(name).task_ended)
    return hooks


def task_ended(database: Database, now: datetime, task_id: str, status: EndedStatus) -> None:
    """Runs every area's hook for a Task that just ended."""
    for hook in _hooks():
        try:
            with database.connect() as db:
                hook(db, now, task_id, status)
        except Exception:
            log.exception("Task %s: an area's end-of-Task hook failed", task_id)
