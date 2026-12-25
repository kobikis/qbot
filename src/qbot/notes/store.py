"""The Owner's Notes: a title, Markdown text and any Attachments, kept in the app's database
(ADR-0002) with each Attachment's bytes in a file beside it.

Only the Owner adds or changes a Note (software-factory ADR-0021): these writes are reached from
the Owner's API, or once the Owner saves Notes qbot proposed (`add`, qbot#70). The agent itself
only searches and proposes (`qbot.notes.gateway_tools`).

A List (qbot#10) is a Note with items in place of text: it comes back with its `items`, and
`qbot.lists.store` changes it (the agent may add items, capped and tagged); here it is only read
or deleted.

Each change is one write transaction (`Database.write`, holding the write lock from its start)
that also rewrites the Note's search entry (`qbot.notes.search`), so the index never disagrees
with the Note. A change that can't be done raises `NoteError` with
the Owner's words.
"""

import sqlite3
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.lists.items import ListItem
from qbot.lists.rows import items_for
from qbot.notes import search
from qbot.notes.files import TYPES, AttachmentFiles, Kind, plain_name, problem

MAX_TITLE = 200
MAX_TEXT = 50_000
MAX_CAPTION = 500
MAX_ATTACHMENTS = 50

NO_SUCH_NOTE = "There's no such Note."
NO_SUCH_ATTACHMENT = "This Note has no such Attachment."
A_LIST = "That's a List: change its items instead."


class NoteError(Exception):
    """A change the Owner asked for that can't be done: `status` for HTTP, and why."""

    def __init__(self, status: int, words: str) -> None:
        super().__init__(words)
        self.status = status
        self.words = words


@dataclass(frozen=True)
class Attachment:
    id: str
    name: str
    kind: Kind
    mime_type: str
    size: int
    caption: str


@dataclass(frozen=True)
class Note:
    id: str
    title: str
    text: str
    created_at: str
    updated_at: str
    attachments: tuple[Attachment, ...]
    items: tuple[ListItem, ...] | None = None
    """A List's items (qbot#10, `qbot.lists`); None for a Note that isn't a List."""


def _check_title(title: str) -> str:
    title = title.strip()
    if len(title) > MAX_TITLE:
        raise NoteError(422, f"A title can be at most {MAX_TITLE} characters.")
    return title


def _check_text(text: str) -> str:
    if len(text) > MAX_TEXT:
        raise NoteError(422, f"A Note's text can be at most {MAX_TEXT:,} characters.")
    return text


def _check_caption(caption: str) -> str:
    caption = " ".join(caption.split())
    if len(caption) > MAX_CAPTION:
        raise NoteError(422, f"A caption can be at most {MAX_CAPTION} characters.")
    return caption


def _attachment(row: Any) -> Attachment:
    return Attachment(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        mime_type=row["mime_type"],
        size=row["size"],
        caption=row["caption"],
    )


def load(db: sqlite3.Connection, note_ids: list[str]) -> list[Note]:
    """These Notes, in this order (an id with no Note is left out)."""
    if not note_ids:
        return []
    marks = ", ".join("?" for _ in note_ids)
    rows = {
        row["id"]: row
        for row in db.execute(f"SELECT * FROM notes WHERE id IN ({marks})", note_ids)  # noqa: S608
    }
    items = items_for(db, note_ids)
    files: dict[str, list[Attachment]] = {}
    for row in db.execute(
        f"SELECT * FROM note_attachments WHERE note_id IN ({marks}) ORDER BY position",  # noqa: S608
        note_ids,
    ):
        files.setdefault(row["note_id"], []).append(_attachment(row))
    return [
        Note(
            id=row["id"],
            title=row["title"],
            text=row["text"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            attachments=tuple(files.get(row["id"], [])),
            items=items.get(row["id"]),
        )
        for note_id in note_ids
        if (row := rows.get(note_id)) is not None
    ]


def find(db: sqlite3.Connection, query: str, limit: int) -> list[Note]:
    """The Notes best matching `query`, best first (`qbot.notes.search`)."""
    ids, _ = search.ranked(db, query, limit)
    return load(db, ids)


def _reindex(db: sqlite3.Connection, note: Note) -> None:
    search.index(
        db,
        note.id,
        title=note.title,
        text=note.text,
        attachments=[(a.name, a.caption) for a in note.attachments],
    )


def add(db: sqlite3.Connection, now: str, title: str, text: str) -> Note:
    """A new Note, in the caller's transaction. Raises `NoteError` when it is too long."""
    note = Note(uuid.uuid4().hex, _check_title(title), _check_text(text), now, now, ())
    db.execute(
        "INSERT INTO notes (id, title, text, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (note.id, note.title, note.text, now, now),
    )
    _reindex(db, note)
    return note


def has(db: sqlite3.Connection, title: str, text: str) -> bool:
    """Whether a Note with exactly these words is there already."""
    row = db.execute("SELECT 1 FROM notes WHERE title = ? AND text = ?", (title, text)).fetchone()
    return row is not None


def import_note(
    db: sqlite3.Connection,
    *,
    title: str,
    text: str,
    created_at: str,
    updated_at: str,
    attachments: Sequence[Attachment] = (),
) -> Note:
    """A Note brought in from software-factory (qbot#22), with its own dates. Each Attachment's
    file must already be in place (`AttachmentFiles.write`); its row comes here. Raises
    `NoteError` when the title or text is too long."""
    note = Note(
        uuid.uuid4().hex,
        _check_title(title),
        _check_text(text),
        created_at,
        updated_at,
        tuple(attachments[:MAX_ATTACHMENTS]),
    )
    db.execute(
        "INSERT INTO notes (id, title, text, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (note.id, note.title, note.text, created_at, updated_at),
    )
    db.executemany(
        "INSERT INTO note_attachments (id, note_id, position, name, kind, mime_type, size, "
        "caption) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                a.id,
                note.id,
                position,
                a.name,
                a.kind,
                a.mime_type,
                a.size,
                _check_caption(a.caption),
            )
            for position, a in enumerate(note.attachments, 1)
        ],
    )
    _reindex(db, note)
    return note


class Notes:
    """The Notes in `database`, with Attachment files under `data_dir`."""

    def __init__(self, database: Database, data_dir: Path, clock: Clock) -> None:
        self._database = database
        self.files = AttachmentFiles(data_dir)
        self._clock = clock

    def _now(self) -> str:
        return timestamp(self._clock())

    def _one(self, db: sqlite3.Connection, note_id: str) -> Note:
        found = load(db, [note_id])
        if not found:
            raise NoteError(404, NO_SUCH_NOTE)
        return found[0]

    def get(self, note_id: str) -> Note:
        with self._database.connect() as db:
            return self._one(db, note_id)

    def page(self, query: str = "", limit: int = 50, offset: int = 0) -> tuple[list[Note], int]:
        """Newest first without search words; with them, best match first. And the total."""
        with self._database.connect() as db:
            if search.words(query):
                ids, total = search.ranked(db, query, limit, offset)
            else:
                ids = [
                    row["id"]
                    for row in db.execute(
                        "SELECT id FROM notes ORDER BY updated_at DESC, seq DESC LIMIT ? OFFSET ?",
                        (limit, offset),
                    )
                ]
                total = db.execute("SELECT count(*) FROM notes").fetchone()[0]
            return load(db, ids), total

    def search(self, query: str, limit: int) -> list[Note]:
        with self._database.connect() as db:
            return find(db, query, limit)

    def create(self, title: str, text: str) -> Note:
        [note] = self.create_many([(title, text)])
        return note

    def create_many(self, notes: Iterable[tuple[str, str]]) -> list[Note]:
        """Several new Notes in one transaction (an import, or a test's fixture)."""
        now = self._now()
        with self._database.connect() as db:
            return [add(db, now, title, text) for title, text in notes]

    def update(
        self,
        note_id: str,
        *,
        title: str | None = None,
        text: str | None = None,
        captions: Mapping[str, str] | None = None,
    ) -> Note:
        """Changes what is given; what is left out stays. `captions` by Attachment id."""
        with self._database.connect() as db:
            note = self._one(db, note_id)
            if note.items is not None:
                raise NoteError(409, A_LIST)
            ids = {a.id for a in note.attachments}
            for attachment_id, caption in (captions or {}).items():
                if attachment_id not in ids:
                    raise NoteError(404, NO_SUCH_ATTACHMENT)
                db.execute(
                    "UPDATE note_attachments SET caption = ? WHERE id = ?",
                    (_check_caption(caption), attachment_id),
                )
            db.execute(
                "UPDATE notes SET title = ?, text = ?, updated_at = ? WHERE id = ?",
                (
                    note.title if title is None else _check_title(title),
                    note.text if text is None else _check_text(text),
                    self._now(),
                    note_id,
                ),
            )
            changed = self._one(db, note_id)
            _reindex(db, changed)
            return changed

    def delete(self, note_id: str) -> None:
        with self._database.connect() as db:
            note = self._one(db, note_id)
            search.remove(db, note_id)
            db.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        for attachment in note.attachments:
            self.files.remove(attachment.id)

    def attach(
        self, note_id: str, name: str, mime_type: str, data: bytes, caption: str = ""
    ) -> Note:
        """Adds a file to the Note, checked first (25 MB, an accepted type, matching contents)."""
        name = plain_name(name)
        refusal = problem(name, mime_type, data)
        if refusal is not None:
            raise NoteError(413 if len(data) > 25 * 1024 * 1024 else 415, refusal)
        caption = _check_caption(caption)
        attachment_id = uuid.uuid4().hex
        # The file is written whole first, outside the write lock; the row naming it comes after.
        if self.get(note_id).items is not None:
            raise NoteError(409, A_LIST)
        self.files.write(attachment_id, data)
        try:
            with self._database.connect() as db:
                note = self._one(db, note_id)
                if len(note.attachments) >= MAX_ATTACHMENTS:
                    raise NoteError(
                        422,
                        f"A Note can have at most {MAX_ATTACHMENTS} Attachments: remove one first.",
                    )
                db.execute(
                    "INSERT INTO note_attachments "
                    "(id, note_id, position, name, kind, mime_type, size, caption) "
                    "VALUES (?, ?, (SELECT coalesce(max(position), 0) + 1 FROM note_attachments "
                    "WHERE note_id = ?), ?, ?, ?, ?, ?)",
                    (
                        attachment_id,
                        note_id,
                        note_id,
                        name,
                        TYPES[mime_type],
                        mime_type,
                        len(data),
                        caption,
                    ),
                )
                db.execute("UPDATE notes SET updated_at = ? WHERE id = ?", (self._now(), note_id))
                changed = self._one(db, note_id)
                _reindex(db, changed)
        except BaseException:
            self.files.remove(attachment_id)
            raise
        return changed

    def detach(self, note_id: str, attachment_id: str) -> Note:
        with self._database.connect() as db:
            note = self._one(db, note_id)
            if attachment_id not in {a.id for a in note.attachments}:
                raise NoteError(404, NO_SUCH_ATTACHMENT)
            db.execute("DELETE FROM note_attachments WHERE id = ?", (attachment_id,))
            db.execute("UPDATE notes SET updated_at = ? WHERE id = ?", (self._now(), note_id))
            changed = self._one(db, note_id)
            _reindex(db, changed)
        self.files.remove(attachment_id)
        return changed

    def attachment(self, note_id: str, attachment_id: str) -> tuple[Attachment, Path]:
        """An Attachment of the Note, and where its bytes are."""
        note = self.get(note_id)
        for attachment in note.attachments:
            if attachment.id == attachment_id:
                return attachment, self.files.path(attachment_id)
        raise NoteError(404, NO_SUCH_ATTACHMENT)
