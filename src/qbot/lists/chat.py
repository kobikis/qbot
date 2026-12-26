"""`list …` and `lists` answered by the app, with no model, the same on every Surface (qbot#10,
ported from software-factory #273). The replies are plain text: an item's words may come from
mail through qbot.

- `list groceries: milk, eggs` makes the List or adds to it ("groceries: added 2 (2 open)");
  `list phones: kobi: 054…, bub: 1234` adds entries, and a key given again changes its value
  ("phones: bub changed from 1234 to 0521112233").
- `list groceries` shows it (`whole`: Slack and Telegram put a tick button under each plain
  item, and call `store.change(…, Toggle(item_id))`); `list phones bub` shows one entry;
  `lists` shows them all.
- `list groceries remove eggs`, `list clear groceries` (the ticked ones).
- `list delete groceries` only asks ("Delete groceries and its 5 items?", `confirm_delete`); the
  Surface shows `DELETE_BUTTONS` and calls `delete_list` on Delete, says `kept_words` on Keep.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from qbot.lists import store
from qbot.lists.items import (
    AddItems,
    Addition,
    Clear,
    ClearList,
    DeleteList,
    EntryItem,
    ListCommand,
    ListRefused,
    Lists,
    PlainItem,
    Remove,
    ShowList,
    counts,
    item_line,
    list_lines,
    list_words,
    parse_list_command,
)
from qbot.notes.store import Note

NO_LISTS = 'No lists yet. Send "list groceries: milk, eggs" to start one.'
DELETE_BUTTONS = ("Delete", "Keep")


@dataclass(frozen=True)
class ConfirmDelete:
    list_id: str
    title: str


@dataclass(frozen=True)
class ListReply:
    text: str
    """The reply, plain text."""
    shown: Note | None = None
    """The List shown or changed (with its items)."""
    confirm_delete: ConfirmDelete | None = None
    """`list delete`: ask Delete / Keep before deleting."""
    whole: bool = False
    """The List was asked for by its name alone: `text` is all of `shown`, which a Surface may
    show with its tick buttons instead."""
    refused: bool = False
    """The command couldn't be done: `text` says why."""


def deleted_words(title: str) -> str:
    return f"Deleted {title}."


def kept_words(title: str) -> str:
    return f"Kept {title}."


def delete_list(db: sqlite3.Connection, list_id: str) -> str:
    """The Owner's Delete after `list delete`: deletes it and says so."""
    return deleted_words(store.delete(db, list_id))


def reply(db: sqlite3.Connection, now: datetime, text: str) -> ListReply | None:
    """The app's answer when `text` is a List command, else None (for the model)."""
    command = parse_list_command(text)
    return None if command is None else answer(db, now, command)


def answer(db: sqlite3.Connection, now: datetime, command: ListCommand) -> ListReply:
    """Does the command. One that may change a List takes the write lock before it reads, so a
    write after its read can't fail as "database is locked"."""
    if not isinstance(command, Lists):
        store.write_first(db)
    if isinstance(command, AddItems):
        try:
            addition, saved = store.add(db, now, command.name, command.items, change_values=True)
        except ListRefused as refused:
            return ListReply(f"Couldn't add to {command.name}: {refused.words}", refused=True)
        return ListReply(_added_words(addition, saved), shown=saved)
    every = store.all_lists(db)
    if isinstance(command, Lists):
        if not every:
            return ListReply(NO_LISTS)
        return ListReply(" · ".join(f"{found.title} ({counts(found.items or ())})"
                                    for found in every))  # fmt: skip
    if isinstance(command, ShowList):
        found, rest = _with_name(every, command.words)
        missing = command.words.split()[0] if command.words.split() else command.words
    else:
        found = next((f for f in every if list_words(f.title) == list_words(command.name)), None)
        rest, missing = "", command.name
    if found is None:
        return ListReply(
            f'There\'s no list named {missing}. Send "lists" to see yours.', refused=True
        )
    try:
        return _on(db, now, command, found, rest)
    except ListRefused as refused:
        return ListReply(f"Couldn't change {found.title}: {refused.words}", refused=True)


def _on(
    db: sqlite3.Connection, now: datetime, command: ListCommand, found: Note, rest: str
) -> ListReply:
    title, items = found.title, found.items or ()
    if isinstance(command, DeleteList):
        many = len(items)
        words = (
            f"Delete {title}? It's empty."
            if many == 0
            else f"Delete {title} and its {many} {'item' if many == 1 else 'items'}?"
        )
        return ListReply(words, shown=found, confirm_delete=ConfirmDelete(found.id, title))
    if isinstance(command, ClearList):
        ticked = sum(isinstance(item, PlainItem) and item.done for item in items)
        if ticked == 0:
            return ListReply(f"{title} has no ticked items.", shown=found)
        after = store.change(db, now, found.id, Clear())
        return ListReply(
            f"{title}: cleared {ticked} ticked {'item' if ticked == 1 else 'items'} "
            f"({counts(after.items or ())})",
            shown=after,
        )
    if not rest:
        return ListReply("\n".join(list_lines(title, items)), shown=found, whole=True)
    verb, _, words = rest.partition(" ")
    if verb.lower() == "remove" and words.strip():
        words = words.strip()
        item = next(
            (i for i in items
             if list_words(i.key if isinstance(i, EntryItem) else i.text) == list_words(words)),
            None,
        )  # fmt: skip
        if item is None:
            return ListReply(f'{title} has no "{words}".', shown=found)
        after = store.change(db, now, found.id, Remove(item.id))
        left = "" if isinstance(item, EntryItem) else f" ({counts(after.items or ())})"
        return ListReply(f"{title}: removed {words}{left}", shown=after)
    entry = next(
        (i for i in items if isinstance(i, EntryItem) and list_words(i.key) == list_words(rest)),
        None,
    )
    if entry is None:
        return ListReply(f'{title} has no key "{rest}".', shown=found)
    return ListReply(item_line(entry), shown=found)


def _with_name(every: list[Note], words: str) -> tuple[Note | None, str]:
    """The List `list <words>` names: the longest name its words start with (a name may have
    spaces), and the Owner's words after it, as typed."""
    said = list_words(words)
    matching = [
        found
        for found in every
        if said == list_words(found.title) or said.startswith(list_words(found.title) + " ")
    ]
    if not matching:
        return None, ""
    found = max(matching, key=lambda f: len(list_words(f.title)))
    rest = " ".join(words.split()[len(list_words(found.title).split()) :])
    return found, rest


def _added_words(addition: Addition, saved: Note) -> str:
    """`groceries: added 3 (5 open)`, `phones: added kobi, bub`, `phones: bub changed from …`."""
    parts: list[str] = []
    if addition.added or addition.already:
        already = f", {len(addition.already)} already there" if addition.already else ""
        parts.append(f"added {len(addition.added)}{already} ({counts(saved.items or ())})")
    if addition.added_keys:
        parts.append(f"added {', '.join(addition.added_keys)}")
    parts.extend(f"{c.key} changed from {c.before} to {c.after}" for c in addition.changed)
    values = {i.key: i.value for i in saved.items or () if isinstance(i, EntryItem)}
    parts.extend(f"{key} is {values.get(key, '')} already" for key in addition.same)
    return f"{saved.title}: {'; '.join(parts)}" if parts else f"{saved.title} ({counts(())})"
