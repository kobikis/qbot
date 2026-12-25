"""What qbot remembers of its past Tasks, in the app's database (ADR-0002), and how it is found.

Each finished Task leaves one entry (`remember`, called when the Task ends): its request, a short
summary of its answer (or why it failed), when it started, whether it read external content
(`qbot.tasks.external_reads`) or the Owner's private data (`task_private_reads`, ADR-0004), and
the names of the files sent with it, never the files. While the Owner has paused memory, nothing
is remembered.

Search splits words as Notes do (`qbot.notes.search`: lowercased, without niqqud or accents,
Hebrew prefix letters and English plurals found too). `recall` takes any of the query's words,
best match first; the Owner's `page` takes entries holding every word, newest first.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from qbot.conversations.store import of_task
from qbot.deps import timestamp
from qbot.notes.search import MIN_QUERY_STEM, MIN_STORED_STEM, file_words, variants, words
from qbot.schedules.service import run_of
from qbot.tasks import external_reads
from qbot.tasks.file_names import file_names

# How much of a request and an answer an entry keeps.
REQUEST_MAX = 2000
SUMMARY_MAX = 1000
PAGE_SIZE = 20
PAGE_LIMIT = 100
RECALL_LIMIT = 10
MAX_QUERY_WORDS = 20
FORGOTTEN_ALREADY = "qbot doesn't remember that (it may be forgotten already)."


@dataclass(frozen=True)
class Entry:
    task_id: str
    at: str
    request: str
    content: str
    failed: bool
    external: bool
    private: bool
    attachments: tuple[str, ...]
    schedule: int | None
    conversation_id: str | None


@dataclass(frozen=True)
class Page:
    entries: list[Entry]
    total: int
    paused: bool


class NotRemembered(Exception):
    """The entry to forget isn't there."""


def _cut(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def summary(answer: str) -> str:
    """A short summary of an answer, as memory keeps it: its start, cut at `SUMMARY_MAX`."""
    return _cut(answer, SUMMARY_MAX)


def paused(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM memory_paused").fetchone() is not None


def set_paused(db: sqlite3.Connection, now: datetime, value: bool) -> None:
    if value:
        db.execute(
            "INSERT OR IGNORE INTO memory_paused (id, since) VALUES (1, ?)", (timestamp(now),)
        )
    else:
        db.execute("DELETE FROM memory_paused")


def _read_private(db: sqlite3.Connection, task_id: str) -> bool:
    row = db.execute("SELECT 1 FROM task_private_reads WHERE task_id = ?", (task_id,)).fetchone()
    return row is not None


def remember(db: sqlite3.Connection, task_id: str) -> bool:
    """Remembers the ended Task `task_id`, unless memory is paused. Returns whether it did. Call
    it in a write transaction (`qbot.tasks.ended` runs it in one)."""
    if paused(db):
        return False
    task = db.execute(
        "SELECT text, started_at, answer, failure FROM tasks WHERE id = ?", (task_id,)
    ).fetchone()
    if task is None:
        return False
    failed = task["answer"] is None
    content = summary((task["failure"] if failed else task["answer"]) or "")
    run = run_of(db, task_id)
    names = file_names(db, task_id)
    request = _cut(task["text"], REQUEST_MAX)
    _forget(db, task_id)
    cursor = db.execute(
        "INSERT INTO memory_entries (task_id, at, request, content, failed, external, private, "
        "attachments, schedule, conversation_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            task_id,
            task["started_at"],
            request,
            content,
            int(failed),
            int(external_reads.has_read(db, task_id)),
            int(_read_private(db, task_id)),
            json.dumps(names),
            None if run is None else run.schedule,
            of_task(db, task_id),
        ),
    )
    _index(db, int(cursor.lastrowid or 0), request, content, names)
    return True


def remember_imported(
    db: sqlite3.Connection,
    *,
    task_id: str,
    at: str,
    request: str,
    answer: str | None,
    failure: str | None,
    external: bool,
    attachments: list[str],
) -> bool:
    """An earlier Task as software-factory's Assistant remembered it (qbot#22): kept and found
    like qbot's own, with no Task or Conversation behind it. False if an entry for that Task id
    is there already."""
    if db.execute("SELECT 1 FROM memory_entries WHERE task_id = ?", (task_id,)).fetchone():
        return False
    failed = answer is None and failure is not None
    content = summary((failure if failed else answer) or "")
    request = _cut(request, REQUEST_MAX)
    cursor = db.execute(
        "INSERT INTO memory_entries (task_id, at, request, content, failed, external, private, "
        "attachments) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
        (task_id, at, request, content, int(failed), int(external), json.dumps(attachments)),
    )
    _index(db, int(cursor.lastrowid or 0), request, content, attachments)
    return True


def _index(db: sqlite3.Connection, seq: int, request: str, content: str, names: list[str]) -> None:
    request_words = words(request)
    content_words = words(content)
    name_words = [w for name in names for w in file_words(name)]
    stored = {*request_words, *content_words, *name_words}
    extra = sorted({v for w in stored for v in variants(w, keep=MIN_STORED_STEM)} - stored)
    db.execute(
        "INSERT INTO memory_search (rowid, request, content, files, variants) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            seq,
            " ".join(request_words),
            " ".join(content_words),
            " ".join(dict.fromkeys(name_words)),
            " ".join(extra),
        ),
    )


def _forget(db: sqlite3.Connection, task_id: str) -> int:
    db.execute(
        "DELETE FROM memory_search WHERE rowid IN "
        "(SELECT seq FROM memory_entries WHERE task_id = ?)",
        (task_id,),
    )
    return db.execute("DELETE FROM memory_entries WHERE task_id = ?", (task_id,)).rowcount


def forget(db: sqlite3.Connection, task_id: str) -> None:
    """Forgets one entry: gone from the Owner's view and from `recall`. Raises NotRemembered."""
    if _forget(db, task_id) == 0:
        raise NotRemembered(FORGOTTEN_ALREADY)


def forget_conversation(db: sqlite3.Connection, conversation_id: str) -> None:
    """Forgets every Task of a Conversation the Owner deletes, remembered or not."""
    rows = db.execute(
        "SELECT task_id FROM conversation_tasks WHERE conversation_id = ?", (conversation_id,)
    ).fetchall()
    for row in rows:
        _forget(db, row["task_id"])


def forget_all(db: sqlite3.Connection) -> int:
    """Forgets every entry. Returns how many there were."""
    db.execute("DELETE FROM memory_search")
    return db.execute("DELETE FROM memory_entries").rowcount


def _word_groups(query: str) -> list[str]:
    """Each query word as an FTS5 group of its forms, quoted so no syntax gets through."""
    groups: list[str] = []
    for word in dict.fromkeys(words(query)[:MAX_QUERY_WORDS]):
        if len(word) < 2:
            continue
        forms = [word, *sorted(variants(word, keep=MIN_QUERY_STEM))]
        groups.append("(" + " OR ".join(f'"{form}"' for form in forms) + ")")
    return groups


_COLUMNS = (
    "e.task_id, e.at, e.request, e.content, e.failed, e.external, e.private, e.attachments, "
    "e.schedule, e.conversation_id"
)


def _entry(row: sqlite3.Row) -> Entry:
    return Entry(
        task_id=row["task_id"],
        at=row["at"],
        request=row["request"],
        content=row["content"],
        failed=bool(row["failed"]),
        external=bool(row["external"]),
        private=bool(row["private"]),
        attachments=tuple(json.loads(row["attachments"])),
        schedule=row["schedule"],
        conversation_id=row["conversation_id"],
    )


def recall(db: sqlite3.Connection, query: str, limit: int = 5) -> list[Entry]:
    """The entries that best match any of the query's words, best first (newest among equals)."""
    groups = _word_groups(query)
    if not groups:
        return []
    rows = db.execute(
        f"SELECT {_COLUMNS} FROM memory_search AS s "  # noqa: S608
        "JOIN memory_entries AS e ON e.seq = s.rowid WHERE memory_search MATCH ? "
        "ORDER BY bm25(memory_search, 4.0, 2.0, 2.0, 1.0), e.at DESC, e.seq DESC LIMIT ?",
        (" OR ".join(groups), min(limit, RECALL_LIMIT)),
    ).fetchall()
    return [_entry(row) for row in rows]


def page(db: sqlite3.Connection, search: str = "", limit: int = PAGE_SIZE) -> Page:
    """What the Owner sees: the entries holding every word of `search` (all without one), newest
    first, the first `limit` of them (at most `PAGE_LIMIT`), and how many there are in all."""
    limit = max(1, min(limit, PAGE_LIMIT))
    groups = _word_groups(search)
    if search.strip() and not groups:
        return Page(entries=[], total=0, paused=paused(db))
    if groups:
        where = "WHERE e.seq IN (SELECT rowid FROM memory_search WHERE memory_search MATCH ?)"
        params: tuple[str, ...] = (" AND ".join(groups),)
    else:
        where, params = "", ()
    rows = db.execute(
        f"SELECT {_COLUMNS} FROM memory_entries AS e {where} "  # noqa: S608
        "ORDER BY e.at DESC, e.seq DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    total = db.execute(
        f"SELECT count(*) FROM memory_entries AS e {where}",  # noqa: S608
        params,
    ).fetchone()[0]
    return Page(entries=[_entry(row) for row in rows], total=int(total), paused=paused(db))
