"""Lists as words (qbot#10, ported from software-factory #273's `lists.ts`): the items the Owner
types, the List commands of a chat, the limits every List keeps, and how a List reads as lines.
Pure, so every Surface (web, Slack, Telegram) reads and words Lists the same way.

A List is a Note with a name and items in place of text. An item is plain text the Owner ticks,
or a `key: value` entry: a key appears once per List, matched whatever its case but kept as first
typed, and a value is kept exactly as typed (a phone number keeps its leading 0).
"""

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from qbot.todos.words import is_todo_list

LISTS_MAX = 50
ITEMS_MAX = 200
ITEM_MAX = 200
KEY_MAX = 40
NAME_MAX = 40

# Who added an item: the Owner, or qbot's agent in a Task (its words may come from mail or a web
# page). Words the Owner edits become theirs.
By = Literal["owner", "agent"]
# What a Task read when a List it read holds the agent's items (`qbot.tasks.external_reads`).
EXTERNAL_LIST = "a List holding items qbot added"


class ListRefused(Exception):
    """A List change that can't be done, in the Owner's words. `status` is for HTTP."""

    def __init__(self, words: str, status: int = 422) -> None:
        super().__init__(words)
        self.words = words
        self.status = status


@dataclass(frozen=True)
class Plain:
    """A plain item as given, before it has an id."""

    text: str


@dataclass(frozen=True)
class Entry:
    """A `key: value` entry as given, before it has an id."""

    key: str
    value: str


type ItemInput = Plain | Entry


@dataclass(frozen=True)
class PlainItem:
    id: str
    text: str
    done: bool = False
    by: By = "owner"
    task_id: str | None = None


@dataclass(frozen=True)
class EntryItem:
    id: str
    key: str
    value: str
    by: By = "owner"
    task_id: str | None = None


type ListItem = PlainItem | EntryItem


@dataclass(frozen=True)
class Contents:
    """A List's name and items, saved or not."""

    title: str
    items: tuple[ListItem, ...]


@dataclass(frozen=True)
class ValueChange:
    """An entry whose value changes, or would."""

    key: str
    before: str
    after: str


@dataclass(frozen=True)
class Addition:
    """What adding to a List did."""

    contents: Contents
    created: bool
    added: list[str] = field(default_factory=list[str])
    """Plain items added, or ticked ones opened again, as given."""
    added_keys: list[str] = field(default_factory=list[str])
    already: list[str] = field(default_factory=list[str])
    """Plain items already open, left as they were."""
    changed: list[ValueChange] = field(default_factory=list[ValueChange])
    held: list[ValueChange] = field(default_factory=list[ValueChange])
    """Values it left, since it may only add: each is for the Owner to decide."""
    same: list[str] = field(default_factory=list[str])
    """Keys given with the value they have (stored key case)."""
    added_before: list[str] = field(default_factory=list[str])
    """Items and keys this same Task added before (a resumed Task runs its last step again)."""


def list_words(text: str) -> str:
    """The words a List's name, an item or a key is matched by: case and spacing aside."""
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


def items_of(text: str) -> list[ItemInput]:
    """The items in what the Owner typed after `list <name>:`: split on commas and new lines,
    each trimmed; in each, the first colon splits a key from its value (kept as typed). With
    nothing before or after the colon it is plain text. Empty ones are dropped."""
    found: list[ItemInput] = []
    for raw in re.split(r"[,\n]", text):
        item = raw.strip()
        if not item:
            continue
        key, colon, value = item.partition(":")
        key, value = key.strip(), value.strip()
        found.append(Entry(key, value) if colon and key and value else Plain(item))
    return found


def name_problem(name: str) -> str | None:
    """Why a List can't have this name, or None when it can."""
    if not name.strip():
        return 'Give the list a name, as in "list groceries: milk, eggs".'
    if len(name.strip()) > NAME_MAX:
        return f"A list's name can be at most {NAME_MAX} characters."
    if ":" in name:
        return (
            "A list's name can't hold a colon: put a space after the colon, "
            'as in "list phones: kobi: 054…".'
        )
    return None


def item_problem(item: ItemInput) -> str | None:
    """Why an item can't go on a List, or None when it can."""
    if isinstance(item, Plain):
        if len(item.text) > ITEM_MAX:
            return f"An item can be at most {ITEM_MAX} characters (one has {len(item.text)})."
        return None
    if len(item.key) > KEY_MAX:
        return f"A key can be at most {KEY_MAX} characters (one has {len(item.key)})."
    if len(item.value) > ITEM_MAX:
        return f"A value can be at most {ITEM_MAX} characters ({item.key}'s has {len(item.value)})."
    return None


def length_problem(title: str, before: int, after: int) -> str | None:
    if after <= ITEMS_MAX:
        return None
    return (
        f"A list holds at most {ITEMS_MAX} items: {title} has {before}, "
        f"and that would make {after}."
    )


def contents_problem(contents: Contents) -> str | None:
    """Why a List can't be saved so (checked again whenever one is saved), or None."""
    problem = name_problem(contents.title)
    if problem is not None:
        return problem
    if len(contents.items) > ITEMS_MAX:
        return f"A list holds at most {ITEMS_MAX} items (this one has {len(contents.items)})."
    keys: set[str] = set()
    for item in contents.items:
        given = Plain(item.text) if isinstance(item, PlainItem) else Entry(item.key, item.value)
        problem = item_problem(given)
        if problem is not None:
            return problem
        if isinstance(item, PlainItem) and not item.text.strip():
            return "An item can't be empty: remove it instead."
        if isinstance(item, EntryItem):
            if not item.key.strip() or not item.value.strip():
                return "An item can't be empty: remove it instead."
            if list_words(item.key) in keys:
                return f"A key appears once in a list: {item.key} is there twice."
            keys.add(list_words(item.key))
    return None


def _plain(items: Sequence[ListItem], text: str) -> tuple[int, PlainItem | None]:
    for at, item in enumerate(items):
        if isinstance(item, PlainItem) and list_words(item.text) == list_words(text):
            return at, item
    return -1, None


def _entry(items: Sequence[ListItem], key: str) -> tuple[int, EntryItem | None]:
    for at, item in enumerate(items):
        if isinstance(item, EntryItem) and list_words(item.key) == list_words(key):
            return at, item
    return -1, None


def add_to_list(
    contents: Contents | None,
    name: str,
    inputs: Sequence[ItemInput],
    *,
    change_values: bool,
    new_id: Callable[[], str],
    by: By = "owner",
    task_id: str | None = None,
) -> Addition:
    """Adds items to a List, or to a new one with the name when there is none. A plain item
    already open is skipped, a ticked one opened again; a key is matched whatever its case and
    keeps the case first typed. A different value replaces the old one only with `change_values`
    (the Owner's); else it is held for the Owner to decide. Raises ListRefused with the limit
    hit, changing nothing."""
    title = contents.title if contents is not None else name.strip()
    problem = name_problem(title)
    for given in inputs:
        problem = problem or item_problem(given)
    if problem is not None:
        raise ListRefused(problem)
    items = list(contents.items if contents is not None else ())
    done = Addition(Contents(title, ()), created=contents is None)

    def by_this_task(item: ListItem) -> bool:
        return task_id is not None and item.by == "agent" and item.task_id == task_id

    for given in inputs:
        if isinstance(given, Plain):
            at, found = _plain(items, given.text)
            if found is None:
                items.append(PlainItem(new_id(), given.text, by=by, task_id=task_id))
                done.added.append(given.text)
                continue
            if found.done:
                items[at] = replace(found, done=False)
                done.added.append(given.text)
            elif by_this_task(found):
                done.added_before.append(given.text)
            else:
                done.already.append(given.text)
            continue
        at, found = _entry(items, given.key)
        if found is None:
            items.append(EntryItem(new_id(), given.key, given.value, by=by, task_id=task_id))
            done.added_keys.append(given.key)
            continue
        if found.value == given.value:
            (done.added_before if by_this_task(found) else done.same).append(found.key)
        elif change_values:
            items[at] = replace(found, value=given.value, by="owner", task_id=None)
            done.changed.append(ValueChange(found.key, found.value, given.value))
        else:
            done.held.append(ValueChange(found.key, found.value, given.value))
    before = len(contents.items) if contents is not None else 0
    problem = length_problem(title, before, len(items))
    if problem is not None:
        raise ListRefused(problem)
    return replace(done, contents=Contents(title, tuple(items)))


# --- The words of a chat ---


@dataclass(frozen=True)
class Lists:
    """`lists`: every List with its counts."""


@dataclass(frozen=True)
class AddItems:
    """`list <name>: <items>`: adds to the List, or makes it."""

    name: str
    items: tuple[ItemInput, ...]


@dataclass(frozen=True)
class ShowList:
    """`list <words>`: the List, one entry, or `remove x`, once the names are known."""

    words: str


@dataclass(frozen=True)
class ClearList:
    name: str


@dataclass(frozen=True)
class DeleteList:
    name: str


type ListCommand = Lists | AddItems | ShowList | ClearList | DeleteList

# `list` or `lists`, with Telegram's `/` and `@bot`, and what follows.
_LIST = re.compile(r"\s*/?(lists?)(?:@\w+)?(?:\s+(.*?))?\s*", re.I | re.S)
_COLON = re.compile(r":(?:\s|\Z)")
_VERB = re.compile(r"(clear|delete)\s+(\S.*)", re.I | re.S)


def parse_list_command(text: str) -> ListCommand | None:
    """The List command a chat message is, or None (`list todos` is the to-do list's). The name
    is the text before the first colon and space, its items after it; with no colon, the words
    after `list`."""
    match = _LIST.fullmatch(text)
    if match is None or is_todo_list(text):
        return None
    rest = (match[2] or "").strip()
    if match[1].lower() == "lists":
        return Lists() if not rest else None
    if not rest:
        return Lists()
    colon = _COLON.search(rest)
    if colon is not None:
        name = rest[: colon.start()].strip()
        items = items_of(rest[colon.start() + 1 :])
        return AddItems(name, tuple(items)) if items else ShowList(name)
    verb = _VERB.fullmatch(rest)
    if verb is not None:
        name = verb[2].strip()
        return ClearList(name) if verb[1].lower() == "clear" else DeleteList(name)
    return ShowList(rest)


# --- A List as lines ---


def counts(items: Sequence[ListItem]) -> str:
    """How a List's heading and `lists` count it: "2 open", "3" entries, "1 open, 1 entry"."""
    plain = [item for item in items if isinstance(item, PlainItem)]
    entries = len(items) - len(plain)
    open_ = f"{sum(not item.done for item in plain)} open"
    if plain and entries:
        return f"{open_}, {entries} {'entry' if entries == 1 else 'entries'}"
    if plain:
        return open_
    return str(entries) if entries else "empty"


def in_order(items: Sequence[ListItem]) -> list[ListItem]:
    """The order every Surface shows a List in: entries, then open items, then ticked ones."""
    plain = [item for item in items if isinstance(item, PlainItem)]
    return [
        *(item for item in items if isinstance(item, EntryItem)),
        *(item for item in plain if not item.done),
        *(item for item in plain if item.done),
    ]


def item_line(item: ListItem) -> str:
    """One item: `key: value`, or a plain item with its box, ticked or not."""
    if isinstance(item, EntryItem):
        return f"{item.key}: {item.value}"
    return f"{'☑' if item.done else '☐'} {item.text}"


def list_lines(title: str, items: Sequence[ListItem]) -> list[str]:
    """A List as chat shows it: its name and counts, then each item on a line (plain text)."""
    return [f"{title} ({counts(items)})", *(item_line(item) for item in in_order(items))]


# --- Changes to one List, its items by id (the Notes page, and Slack's and Telegram's buttons) ---


@dataclass(frozen=True)
class Toggle:
    """Ticks a plain item, or unticks a ticked one."""

    item_id: str


@dataclass(frozen=True)
class Remove:
    item_id: str


@dataclass(frozen=True)
class Clear:
    """Removes every ticked item."""


@dataclass(frozen=True)
class Move:
    """Moves an item to place `to` (0 is the first; past the end is the last)."""

    item_id: str
    to: int


@dataclass(frozen=True)
class Edit:
    """A plain item's text, or an entry's key or value. The words become the Owner's."""

    item_id: str
    text: str | None = None
    key: str | None = None
    value: str | None = None


@dataclass(frozen=True)
class AddTyped:
    """Items as typed in chat (`milk, bub: 1234`), added as `list` adds them."""

    items: tuple[ItemInput, ...]


type ListChange = Toggle | Remove | Clear | Move | Edit | AddTyped
