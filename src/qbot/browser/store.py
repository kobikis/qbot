"""Settings → Browser's one switch (ADR-0007): off until the Owner turns it on, with no list of
allowed sites. Every Task's Browser tools read it on each call, Schedules' and Watches' too."""

import sqlite3
from datetime import datetime

from qbot.deps import timestamp


def enabled(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM browser_enabled").fetchone() is not None


def set_enabled(db: sqlite3.Connection, now: datetime, value: bool) -> None:
    if value:
        db.execute(
            "INSERT OR IGNORE INTO browser_enabled (id, since) VALUES (1, ?)", (timestamp(now),)
        )
    else:
        db.execute("DELETE FROM browser_enabled")
