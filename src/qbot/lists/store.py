"""The Owner's Lists, kept as Notes in the app's database (qbot#10, ADR-0002).

Every change reads the List, works it out with `qbot.lists.items` and saves it whole (its items
rewritten, its search entry too), checking the limits again: 50 Lists, each name once whatever
its case, 200 items, 200 characters an item or value, 40 a key or name.

Every function that writes begins with a write, so it takes the write lock first and waits for
another writer rather than failing "database is locked" after a read. A route runs it inside
`qbot.deps.writing`. The agent reaches only `add` (tagged `by="agent"`, values never changed),
`tick` and, once the Owner approves its Proposal, `set_value` (`qbot.lists.gateway_tools`).
"""

import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from qbot.deps import timestamp
from qbot.lists.items import (
    LISTS_MAX,
    Addition,
    AddTyped,
    By,
    Clear,
    Contents,
    Edit,
    Entry,
    EntryItem,
    ItemInput,
    ListChange,
    ListItem,
    ListRefused,
    Move,
    PlainItem,
    Remove,
    Toggle,
    ValueChange,
    add_to_list,
    contents_problem,
    list_words,
    name_problem,
)
from qbot.notes import search
from qbot.notes.store import Note, load

GONE = "That list is gone (it may be deleted already)."
FULL = f"There are {LISTS_MAX} lists already, the most there can be: delete one first."


def _new_id() -> str:
    return uuid.uuid4().hex


def write_first(db: sqlite3.Connection) -> None:
    """Takes the write lock (a write that changes nothing), waiting for another writer."""
    db.execute("UPDATE lists SET name_key = name_key WHERE 0")


def all_lists(db: sqlite3.Connection) -> list[Note]:
    """Every List, oldest first."""
    ids = [
        row["id"]
        for row in db.execute("SELECT notes.id FROM lists JOIN notes ON notes.id = lists.note_id "
                              "ORDER BY notes.seq")
    ]  # fmt: skip
    return load(db, ids)


def named(db: sqlite3.Connection, name: str) -> Note | None:
    """The List of that name, whatever its case and spacing."""
    row = db.execute("SELECT note_id FROM lists WHERE name_key = ?", (list_words(name),)).fetchone()
    return None if row is None else get(db, row["note_id"])


def get(db: sqlite3.Connection, list_id: str) -> Note:
    found = load(db, [list_id])
    if not found or found[0].items is None:
        raise ListRefused(GONE, 404)
    return found[0]


def contents(note: Note) -> Contents:
    return Contents(note.title, note.items or ())


def _index_text(items: Sequence[ListItem]) -> str:
    return "\n".join(
        item.text if isinstance(item, PlainItem) else f"{item.key} {item.value}" for item in items
    )


def _save(db: sqlite3.Connection, now: datetime, saved: Contents, list_id: str | None) -> Note:
    title = saved.title.strip()
    saved = replace(saved, title=title)
    problem = contents_problem(saved)
    if problem is not None:
        raise ListRefused(problem)
    key = list_words(title)
    other = db.execute(
        "SELECT notes.title FROM lists JOIN notes ON notes.id = lists.note_id "
        "WHERE lists.name_key = ? AND lists.note_id IS NOT ?",
        (key, list_id),
    ).fetchone()
    if other is not None:
        raise ListRefused(f"There's a list named {other['title']} already.", 409)
    at = timestamp(now)
    if list_id is None:
        if db.execute("SELECT count(*) FROM lists").fetchone()[0] >= LISTS_MAX:
            raise ListRefused(FULL)
        list_id = _new_id()
        db.execute(
            "INSERT INTO notes (id, title, text, created_at, updated_at) VALUES (?, ?, '', ?, ?)",
            (list_id, title, at, at),
        )
        db.execute("INSERT INTO lists (note_id, name_key) VALUES (?, ?)", (list_id, key))
    else:
        db.execute("UPDATE notes SET title = ?, updated_at = ? WHERE id = ?", (title, at, list_id))
        db.execute("UPDATE lists SET name_key = ? WHERE note_id = ?", (key, list_id))
        db.execute("DELETE FROM list_items WHERE note_id = ?", (list_id,))
    db.executemany(
        "INSERT INTO list_items (id, note_id, position, text, done, key, value, by, task_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (item.id, list_id, position, item.text, int(item.done), None, None, item.by,
             item.task_id)
            if isinstance(item, PlainItem)
            else (item.id, list_id, position, None, 0, item.key, item.value, item.by,
                  item.task_id)
            for position, item in enumerate(saved.items)
        ],
    )  # fmt: skip
    search.index(db, list_id, title=title, text=_index_text(saved.items), attachments=[])
    return get(db, list_id)


def create(db: sqlite3.Connection, now: datetime, title: str) -> Note:
    """A new, empty List (the Notes page's New list)."""
    write_first(db)
    problem = name_problem(title)
    if problem is not None:
        raise ListRefused(problem)
    return _save(db, now, Contents(title.strip(), ()), None)


def import_list(
    db: sqlite3.Connection,
    now: datetime,
    title: str,
    items: Sequence[ListItem],
    *,
    created_at: str,
    updated_at: str,
) -> Note:
    """A List brought in from software-factory (qbot#22), whole: its items in order (ticked,
    and the agent's tagged as such) and its dates. Raises ListRefused, with 409 for a name
    already taken."""
    write_first(db)
    problem = name_problem(title)
    if problem is not None:
        raise ListRefused(problem)
    note = _save(db, now, Contents(title.strip(), tuple(items)), None)
    db.execute(
        "UPDATE notes SET created_at = ?, updated_at = ? WHERE id = ?",
        (created_at, updated_at, note.id),
    )
    return get(db, note.id)


def add(
    db: sqlite3.Connection,
    now: datetime,
    name: str,
    inputs: Sequence[ItemInput],
    *,
    change_values: bool,
    by: By = "owner",
    task_id: str | None = None,
) -> tuple[Addition, Note]:
    """Adds to the List of that name, or to a new one; changes a value only with
    `change_values` (the Owner's). Returns what it did and the List as saved."""
    write_first(db)
    found = named(db, name)
    if found is None and db.execute("SELECT count(*) FROM lists").fetchone()[0] >= LISTS_MAX:
        raise ListRefused(FULL)
    addition = add_to_list(
        None if found is None else contents(found),
        name,
        inputs,
        change_values=change_values,
        new_id=_new_id,
        by=by,
        task_id=task_id,
    )
    return addition, _save(db, now, addition.contents, None if found is None else found.id)


def _at(note: Note, item_id: str) -> int:
    for position, item in enumerate(note.items or ()):
        if item.id == item_id:
            return position
    raise ListRefused(f"{note.title} has no such item (it may be removed already).", 404)


def _edited(item: ListItem, edit: Edit) -> ListItem:
    """The Owner's words over an item: theirs now, whoever added it."""
    if isinstance(item, PlainItem):
        text = item.text if edit.text is None else edit.text.strip()
        return PlainItem(item.id, text, item.done)
    key = item.key if edit.key is None else edit.key.strip()
    value = item.value if edit.value is None else edit.value.strip()
    return EntryItem(item.id, key, value)


def change(db: sqlite3.Connection, now: datetime, list_id: str, what: ListChange) -> Note:
    """One change to a List, by its id; an item by its id. Raises ListRefused with why not."""
    write_first(db)
    note = get(db, list_id)
    if isinstance(what, AddTyped):
        return add(db, now, note.title, what.items, change_values=True)[1]
    items = list(note.items or ())
    match what:
        case Clear():
            items = [item for item in items if not (isinstance(item, PlainItem) and item.done)]
        case Toggle(item_id=item_id):
            at = _at(note, item_id)
            item = items[at]
            if not isinstance(item, PlainItem):
                raise ListRefused("Only a plain item can be ticked.")
            items[at] = replace(item, done=not item.done)
        case Remove(item_id=item_id):
            del items[_at(note, item_id)]
        case Move(item_id=item_id, to=to):
            item = items.pop(_at(note, item_id))
            items.insert(max(0, min(to, len(items))), item)
        case Edit():
            at = _at(note, what.item_id)
            items[at] = _edited(items[at], what)
    return _save(db, now, Contents(note.title, tuple(items)), note.id)


@dataclass(frozen=True)
class Ticked:
    """What ticking (or unticking) items by their words did, each as the List has it."""

    changed: list[str]
    already: list[str]
    """Those that were so already."""
    missing: list[str]
    """Words no plain item has, as given."""


def tick(
    db: sqlite3.Connection, now: datetime, name: str, texts: Sequence[str], *, done: bool
) -> tuple[Ticked, Note]:
    """Ticks the plain items with these words on the List of that name, or unticks them. It sets
    rather than toggles, so doing it twice does nothing more. Raises ListRefused when there is no
    such List."""
    write_first(db)
    found = named(db, name)
    if found is None:
        raise ListRefused(f"There's no list named {name}.", 404)
    items = list(found.items or ())
    changed: list[str] = []
    already: list[str] = []
    missing: list[str] = []
    for text in texts:
        at = [
            position
            for position, item in enumerate(items)
            if isinstance(item, PlainItem) and list_words(item.text) == list_words(text)
        ]
        if not at:
            missing.append(text)
        for position in at:
            item = items[position]
            if not isinstance(item, PlainItem):
                continue
            (already if item.done == done else changed).append(item.text)
            items[position] = replace(item, done=done)
    saved = _save(db, now, Contents(found.title, tuple(items)), found.id) if changed else found
    return Ticked(changed, already, missing), saved


def set_value(
    db: sqlite3.Connection, now: datetime, name: str, key: str, value: str
) -> tuple[Note, ValueChange | None]:
    """Sets an existing entry's value: the Owner's Approve of qbot's Proposal. The change made,
    or None when the value was that already."""
    write_first(db)
    found = named(db, name)
    if found is None:
        raise ListRefused(f"There's no list named {name} now.", 404)
    if not any(isinstance(i, EntryItem) and list_words(i.key) == list_words(key)
               for i in found.items or ()):  # fmt: skip
        raise ListRefused(f"{found.title} has no key {key} now.", 404)
    addition, saved = add(db, now, found.title, [Entry(key, value)], change_values=True)
    return saved, (addition.changed[0] if addition.changed else None)


def delete(db: sqlite3.Connection, list_id: str) -> str:
    """Deletes a List and its items. Its name."""
    write_first(db)
    note = get(db, list_id)
    search.remove(db, list_id)
    db.execute("DELETE FROM notes WHERE id = ?", (list_id,))
    return note.title
