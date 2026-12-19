"""Conversations in the app's database: who belongs where, what waits, and the private-read flag.

Each function takes a connection in the caller's transaction (`Database.connect()`).
"""

import sqlite3
import uuid
from dataclasses import dataclass

# How long a Conversation's name, its first message, may be.
TITLE_LENGTH = 80
# The most Conversations the Chat page lists.
LISTED = 100


def title_of(text: str) -> str:
    """A Conversation's name: its first message on one line, cut short."""
    line = " ".join(text.split())
    return line if len(line) <= TITLE_LENGTH else line[: TITLE_LENGTH - 1].rstrip() + "…"


def create(db: sqlite3.Connection, first: str, now: str) -> str:
    conversation_id = uuid.uuid4().hex
    db.execute(
        "INSERT INTO conversations (id, title, started_at, active_at) VALUES (?, ?, ?, ?)",
        (conversation_id, title_of(first), now, now),
    )
    return conversation_id


def exists(db: sqlite3.Connection, conversation_id: str) -> bool:
    row = db.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return row is not None


def add_task(db: sqlite3.Connection, conversation_id: str, task_id: str, now: str) -> None:
    """The Task (started or queued) is the Conversation's latest message."""
    db.execute(
        "INSERT INTO conversation_tasks (task_id, conversation_id) VALUES (?, ?)",
        (task_id, conversation_id),
    )
    db.execute("UPDATE conversations SET active_at = ? WHERE id = ?", (now, conversation_id))


def of_task(db: sqlite3.Connection, task_id: str) -> str | None:
    row = db.execute(
        "SELECT conversation_id FROM conversation_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    return None if row is None else row["conversation_id"]


def busy(db: sqlite3.Connection, conversation_id: str) -> bool:
    """Whether a Task of it is working or waiting, so a new message queues behind it."""
    row = db.execute(
        "SELECT 1 FROM conversation_tasks c "
        "LEFT JOIN tasks t ON t.id = c.task_id LEFT JOIN queued_tasks q ON q.id = c.task_id "
        "WHERE c.conversation_id = ? AND (t.status = 'working' OR q.id IS NOT NULL) LIMIT 1",
        (conversation_id,),
    ).fetchone()
    return row is not None


def enqueue(db: sqlite3.Connection, task_id: str, text: str, now: str) -> None:
    db.execute(
        "INSERT INTO queued_tasks (id, text, queued_at) VALUES (?, ?, ?)", (task_id, text, now)
    )


@dataclass(frozen=True)
class Queued:
    id: str
    conversation_id: str
    text: str
    queued_at: str


def _queued(row: sqlite3.Row) -> Queued:
    return Queued(
        id=row["id"],
        conversation_id=row["conversation_id"],
        text=row["text"],
        queued_at=row["queued_at"],
    )


_QUEUED = (
    "SELECT q.id, q.text, q.queued_at, c.conversation_id FROM queued_tasks q "
    "JOIN conversation_tasks c ON c.task_id = q.id "
)


def queued(db: sqlite3.Connection, task_id: str) -> Queued | None:
    row = db.execute(_QUEUED + "WHERE q.id = ?", (task_id,)).fetchone()
    return None if row is None else _queued(row)


def take_next(db: sqlite3.Connection, conversation_id: str) -> Queued | None:
    """The Conversation's oldest waiting message, taken off the queue."""
    row = db.execute(
        _QUEUED + "WHERE c.conversation_id = ? ORDER BY q.rowid LIMIT 1", (conversation_id,)
    ).fetchone()
    if row is None:
        return None
    db.execute("DELETE FROM queued_tasks WHERE id = ?", (row["id"],))
    return _queued(row)


def waiting(db: sqlite3.Connection) -> list[str]:
    """Conversations with a message waiting and no Task working: their queue can move."""
    rows = db.execute(
        "SELECT c.conversation_id FROM queued_tasks q "
        "JOIN conversation_tasks c ON c.task_id = q.id WHERE NOT EXISTS ("
        "SELECT 1 FROM conversation_tasks w JOIN tasks t ON t.id = w.task_id "
        "WHERE w.conversation_id = c.conversation_id AND t.status = 'working') "
        "GROUP BY c.conversation_id ORDER BY MIN(q.rowid)"
    ).fetchall()
    return [row["conversation_id"] for row in rows]


def read_private(db: sqlite3.Connection, conversation_id: str) -> bool:
    row = db.execute(
        "SELECT read_private FROM conversations WHERE id = ?", (conversation_id,)
    ).fetchone()
    return row is not None and bool(row["read_private"])


def mark_read_private(db: sqlite3.Connection, conversation_id: str) -> None:
    db.execute("UPDATE conversations SET read_private = 1 WHERE id = ?", (conversation_id,))


@dataclass(frozen=True)
class Summary:
    id: str
    title: str
    started_at: str
    active_at: str
    task_count: int


def latest(db: sqlite3.Connection, limit: int = LISTED) -> tuple[int, list[Summary]]:
    """How many Conversations there are, and the most recently active ones, latest first."""
    count: int = db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
    rows = db.execute(
        "SELECT v.id, v.title, v.started_at, v.active_at, "
        "(SELECT COUNT(*) FROM conversation_tasks c WHERE c.conversation_id = v.id) AS tasks "
        "FROM conversations v ORDER BY v.active_at DESC, v.rowid DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return count, [
        Summary(
            id=row["id"],
            title=row["title"],
            started_at=row["started_at"],
            active_at=row["active_at"],
            task_count=row["tasks"],
        )
        for row in rows
    ]


def model_choice(db: sqlite3.Connection, conversation_id: str) -> str | None:
    """The Chat page's model picker as the Owner last left it here: a Claude model's id, or None
    for Auto."""
    row = db.execute(
        "SELECT model_choice FROM conversations WHERE id = ?", (conversation_id,)
    ).fetchone()
    return None if row is None else row["model_choice"]


def remember_model_choice(db: sqlite3.Connection, conversation_id: str, model: str | None) -> None:
    db.execute("UPDATE conversations SET model_choice = ? WHERE id = ?", (model, conversation_id))
