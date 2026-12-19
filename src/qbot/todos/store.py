"""The Owner's to-do list, in the app's database (qbot#13, ported from software-factory #263).

The Owner adds one on any Surface; qbot adds one with its `add_todo` tool (capped and deduped).
Only the Owner marks one done, snoozes it until tomorrow or next week, or deletes it. An open one
with the same words from the last 7 days isn't added again; a done one is forgotten 7 days after.
Every function takes a connection and the clock's `now`; days are in the Owner's time zone
(`qbot.time_zone`). Slack and Telegram call these too. One that writes
begins with a write (it forgets old done to-dos), so it waits for another writer rather than
failing; a route runs it in `qbot.deps.writing`. Reading the list writes nothing.
"""

import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from qbot.deps import timestamp
from qbot.time_zone import owner_zone
from qbot.todos.words import due_day, local_date

TEXT_LIMIT = 200
MAX_OPEN = 200
KEPT_DAYS = 7

# Where the Owner added one (qbot.chat_commands.ChatCommandContext.surface).
Surface = Literal["web", "slack", "telegram"]
Change = Literal["done", "snooze-tomorrow", "snooze-next-week"]
CHANGES: tuple[Change, ...] = ("done", "snooze-tomorrow", "snooze-next-week")

NO_WORDS = "A to-do needs some words."
TOO_LONG = f"A to-do is at most {TEXT_LIMIT} characters."
DUE_REFUSAL = (
    "A to-do's due date is a day: YYYY-MM-DD, today, tomorrow, a weekday, next week, "
    "or a date like 25 dec."
)
FULL = f"Your to-do list is full: {MAX_OPEN} open. Mark some done or delete them first."
NO_SUCH_TODO = "There's no such to-do."


class TodoRefused(Exception):
    """The Owner's words for why a to-do wasn't added or changed."""


class AlreadyListed(TodoRefused):
    """The same words are open on the list already."""


class NoSuchTodo(Exception):
    pass


class TodoView(BaseModel):
    """One to-do, as every Surface shows it. Its text may come from mail through qbot: show it as
    plain text, never as links or Markdown."""

    id: str
    number: int
    text: str
    due: str | None
    # How the due day reads next to it: "due today", "due 2026-12-25", "was due 2026-12-01".
    dueText: str | None
    source: Literal["owner", "qbot"]
    # Where the Owner added it; None for qbot's.
    surface: Surface | None
    # The Task qbot added it in, and that Task's request.
    taskId: str | None
    taskText: str | None
    status: Literal["open", "done"]
    createdAt: str
    # YYYY-MM-DD: hidden from the open list until that day.
    snoozedUntil: str | None
    doneAt: str | None


class TodoList(BaseModel):
    """The To-dos page: open ones (overdue first, then by due day, then those with none), those
    snoozed past today, and those done in the last 7 days (latest first)."""

    today: str
    open: list[TodoView]
    snoozed: list[TodoView]
    done: list[TodoView]


def today(now: datetime) -> str:
    """Today in the Owner's time zone, as YYYY-MM-DD."""
    return local_date(now, owner_zone())


def normalised(text: str) -> str:
    """The words a to-do is compared by: case, spacing and closing punctuation aside."""
    words = " ".join(unicodedata.normalize("NFKC", text).lower().split())
    return re.sub(r"[.!?;:,]+$", "", words)


def one_line(text: str) -> str:
    return " ".join(text.split())


def due_text(due: str | None, on: str) -> str | None:
    if due is None:
        return None
    if due < on:
        return f"was due {due}"
    return "due today" if due == on else f"due {due}"


def is_shown_open(todo: TodoView, on: str) -> bool:
    """An open to-do not snoozed past `on`."""
    return todo.status == "open" and (todo.snoozedUntil is None or todo.snoozedUntil <= on)


_SELECT = (
    "SELECT todos.*, tasks.text AS task_text FROM todos "
    "LEFT JOIN tasks ON tasks.id = todos.task_id "
)


def _view(row: sqlite3.Row, on: str) -> TodoView:
    return TodoView(
        id=row["id"],
        number=row["number"],
        text=row["text"],
        due=row["due"],
        dueText=due_text(row["due"], on),
        source=row["source"],
        surface=row["surface"],
        taskId=row["task_id"],
        taskText=row["task_text"],
        status=row["status"],
        createdAt=row["created_at"],
        snoozedUntil=row["snoozed_until"],
        doneAt=row["done_at"],
    )


def _prune(db: sqlite3.Connection, now: datetime) -> None:
    cutoff = timestamp(now - timedelta(days=KEPT_DAYS))
    db.execute("DELETE FROM todos WHERE status = 'done' AND done_at < ?", (cutoff,))


def _duplicate(db: sqlite3.Connection, now: datetime, text: str) -> int | None:
    """The number of the open to-do with the same words from the last 7 days, if any."""
    row = db.execute(
        "SELECT number FROM todos WHERE status = 'open' AND words = ? AND created_at >= ? "
        "ORDER BY number LIMIT 1",
        (normalised(text), timestamp(now - timedelta(days=KEPT_DAYS))),
    ).fetchone()
    return None if row is None else row["number"]


def _open_count(db: sqlite3.Connection) -> int:
    return db.execute("SELECT count(*) FROM todos WHERE status = 'open'").fetchone()[0]


def _get(db: sqlite3.Connection, now: datetime, todo_id: str) -> TodoView:
    row = db.execute(_SELECT + "WHERE todos.id = ?", (todo_id,)).fetchone()
    if row is None:
        raise NoSuchTodo(todo_id)
    return _view(row, today(now))


def _create(
    db: sqlite3.Connection,
    now: datetime,
    *,
    text: str,
    due: str | None,
    source: Literal["owner", "qbot"],
    surface: Surface | None,
    task_id: str | None,
) -> TodoView:
    todo_id = uuid.uuid4().hex
    db.execute(
        "INSERT INTO todos (id, text, words, due, source, surface, task_id, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)",
        (todo_id, text, normalised(text), due, source, surface, task_id, timestamp(now)),
    )
    return _get(db, now, todo_id)


def add(
    db: sqlite3.Connection, now: datetime, text: str, due: str | None, surface: Surface
) -> TodoView:
    """The Owner adds one, in their words. `due` is a date or day words ("friday", "25 dec"),
    read in the Owner's time zone. Raises TodoRefused, in words for the Owner."""
    text = one_line(text)
    if text == "":
        raise TodoRefused(NO_WORDS)
    if len(text) > TEXT_LIMIT:
        raise TodoRefused(TOO_LONG)
    day: str | None = None
    if due is not None and due.strip() != "":
        day = due_day(due, today(now))
        if day is None:
            raise TodoRefused(DUE_REFUSAL)
    _prune(db, now)
    already = _duplicate(db, now, text)
    if already is not None:
        raise TodoRefused(f"That's already on your to-do list (#{already}).")
    if _open_count(db) >= MAX_OPEN:
        raise TodoRefused(FULL)
    return _create(db, now, text=text, due=day, source="owner", surface=surface, task_id=None)


QbotOutcome = Literal["added", "added before", "already", "full"]


def add_from_qbot(
    db: sqlite3.Connection, now: datetime, task_id: str, text: str, due: str | None
) -> tuple[QbotOutcome, TodoView | None]:
    """qbot adds one in a Task (its text checked and on one line, `due` a calendar day): added,
    added before by this same Task (a resumed Task re-runs its last step), already on the list
    (that one is returned), or not, the list being full."""
    _prune(db, now)
    already = _duplicate(db, now, text)
    if already is not None:
        todo = find(db, now, str(already))
        return ("added before" if todo.taskId == task_id else "already"), todo
    if _open_count(db) >= MAX_OPEN:
        return "full", None
    todo = _create(db, now, text=text, due=due, source="qbot", surface=None, task_id=task_id)
    return "added", todo


def import_todo(
    db: sqlite3.Connection,
    now: datetime,
    *,
    text: str,
    due: str | None,
    source: Literal["owner", "qbot"],
    surface: Surface | None,
    done: bool,
    created_at: str,
    snoozed_until: str | None,
    done_at: str | None,
) -> TodoView:
    """A to-do brought in from software-factory (qbot#22), as it was there: open or done, its
    due and snoozed days and its dates. It gets the next number. Raises TodoRefused for words
    that won't do, or one already open with the same words."""
    text = one_line(text)
    if text == "":
        raise TodoRefused(NO_WORDS)
    if len(text) > TEXT_LIMIT:
        raise TodoRefused(TOO_LONG)
    if not done:
        row = db.execute(
            "SELECT number FROM todos WHERE status = 'open' AND words = ?", (normalised(text),)
        ).fetchone()
        if row is not None:
            raise AlreadyListed(f"That's already on your to-do list (#{row['number']}).")
        if _open_count(db) >= MAX_OPEN:
            raise TodoRefused(FULL)
    todo_id = uuid.uuid4().hex
    db.execute(
        "INSERT INTO todos (id, text, words, due, source, surface, status, created_at, "
        "snoozed_until, done_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            todo_id,
            text,
            normalised(text),
            due,
            source,
            surface,
            "done" if done else "open",
            created_at,
            None if done else snoozed_until,
            done_at if done else None,
        ),
    )
    return _get(db, now, todo_id)


def find(db: sqlite3.Connection, now: datetime, ref: str) -> TodoView:
    """A to-do by its id, or its number as chat names it ("3" or "#3"). Raises NoSuchTodo."""
    number = re.fullmatch(r"#?(\d{1,9})", ref.strip())
    if number is not None:
        row = db.execute(_SELECT + "WHERE todos.number = ?", (int(number[1]),)).fetchone()
        if row is not None:
            return _view(row, today(now))
    return _get(db, now, ref)


def change(db: sqlite3.Connection, now: datetime, ref: str, what: Change) -> TodoView:
    """Done, or Snooze until tomorrow or next week (the Monday after today)."""
    _prune(db, now)
    todo = find(db, now, ref)
    if what == "done":
        db.execute(
            "UPDATE todos SET status = 'done', done_at = ?, snoozed_until = NULL WHERE id = ?",
            (timestamp(now), todo.id),
        )
    else:
        if todo.status != "open":
            raise TodoRefused(f"To-do #{todo.number} is already done.")
        until = due_day("tomorrow" if what == "snooze-tomorrow" else "next week", today(now))
        db.execute("UPDATE todos SET snoozed_until = ? WHERE id = ?", (until, todo.id))
    return _get(db, now, todo.id)


def delete(db: sqlite3.Connection, now: datetime, ref: str) -> TodoView:
    _prune(db, now)
    todo = find(db, now, ref)
    db.execute("DELETE FROM todos WHERE id = ?", (todo.id,))
    return todo


def listing(db: sqlite3.Connection, now: datetime) -> TodoList:
    on = today(now)
    kept = timestamp(now - timedelta(days=KEPT_DAYS))
    rows = db.execute(
        _SELECT + "WHERE todos.status = 'open' OR todos.done_at >= ? ORDER BY todos.number",
        (kept,),
    )
    todos = [_view(row, on) for row in rows]
    open_ = sorted(
        (todo for todo in todos if is_shown_open(todo, on)),
        key=lambda todo: (todo.due or "9999", todo.number),
    )
    snoozed = sorted(
        (todo for todo in todos if todo.status == "open" and not is_shown_open(todo, on)),
        key=lambda todo: (todo.snoozedUntil or "", todo.number),
    )
    done = sorted(
        (todo for todo in todos if todo.status == "done"),
        key=lambda todo: todo.doneAt or "",
        reverse=True,
    )
    return TodoList(today=on, open=open_, snoozed=snoozed, done=done)
