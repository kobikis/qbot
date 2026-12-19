"""A List's items as the database keeps them (`list_items`, migration 0007). The Notes store
reads them here, so a Note that is a List comes back with its items."""

import sqlite3
from collections.abc import Sequence

from qbot.lists.items import EntryItem, ListItem, PlainItem


def _item(row: sqlite3.Row) -> ListItem:
    if row["key"] is not None:
        return EntryItem(row["id"], row["key"], row["value"], row["by"], row["task_id"])
    return PlainItem(row["id"], row["text"], bool(row["done"]), row["by"], row["task_id"])


def items_for(db: sqlite3.Connection, note_ids: Sequence[str]) -> dict[str, tuple[ListItem, ...]]:
    """The items of each of these Notes that is a List, in order (a plain Note isn't a key)."""
    if not note_ids:
        return {}
    marks = ", ".join("?" for _ in note_ids)
    found: dict[str, list[ListItem]] = {
        row["note_id"]: []
        for row in db.execute(
            f"SELECT note_id FROM lists WHERE note_id IN ({marks})",  # noqa: S608
            list(note_ids),
        )
    }
    for row in db.execute(
        f"SELECT * FROM list_items WHERE note_id IN ({marks}) ORDER BY position",  # noqa: S608
        list(note_ids),
    ):
        found[row["note_id"]].append(_item(row))
    return {note_id: tuple(items) for note_id, items in found.items()}
