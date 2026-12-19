"""The Owner's Facts in the app's database, in their order (ported from software-factory #260).

Every function takes a connection in its transaction. One that writes begins with a write, so it
waits for SQLite's write lock instead of failing once another connection has committed.
"""

import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime

from qbot.deps import timestamp

# The most Facts the Owner can keep: every one goes with every Task.
FACTS_MAX = 50
# The longest a Fact can be, in characters.
FACT_MAX_LENGTH = 300

NO_WORDS = "A fact needs some words."
TOO_LONG = f"A fact can be at most {FACT_MAX_LENGTH} characters."
FULL = f"There are {FACTS_MAX} facts already, the most there can be: forget one first."
NO_SUCH_FACT = "There's no such fact (it may be forgotten already)."
# Said wherever the Owner adds Facts: what a Fact reaches, and where secrets go instead.
PRIVACY_NOTE = (
    "Facts go with every question and can end up in web searches and MCP calls, so don't put "
    "secrets or sensitive details there; keep those in Notes."
)


@dataclass(frozen=True)
class Fact:
    id: str
    text: str


class FactRefused(Exception):
    """Why a Fact wasn't added or changed, in the Owner's words."""


class NoSuchFact(LookupError):
    def __init__(self) -> None:
        super().__init__(NO_SUCH_FACT)


_SPACE = re.compile(r"\s+")


def fact_text(text: str) -> str:
    """A Fact's words as they are kept: whitespace folded to single spaces, trimmed. A Fact is
    one line of the system prompt."""
    return _SPACE.sub(" ", text).strip()


def fact_problem(text: str) -> str | None:
    """Why these words won't do as a Fact (none, or too many characters once folded), or None."""
    folded = fact_text(text)
    if folded == "":
        return NO_WORDS
    if len(folded) > FACT_MAX_LENGTH:
        return TOO_LONG
    return None


def _checked(text: str) -> str:
    problem = fact_problem(text)
    if problem is not None:
        raise FactRefused(problem)
    return fact_text(text)


def _write(db: sqlite3.Connection) -> None:
    # A write first: the transaction takes the write lock now, before it reads.
    db.execute("UPDATE facts SET position = position WHERE 0")


def listing(db: sqlite3.Connection) -> list[Fact]:
    """Every Fact, in the Owner's order."""
    rows = db.execute("SELECT id, text FROM facts ORDER BY position, rowid").fetchall()
    return [Fact(id=row["id"], text=row["text"]) for row in rows]


def number_of(facts: list[Fact], text: str) -> int | None:
    """The number (from 1) of the Fact with these words, once folded, or None."""
    folded = fact_text(text)
    return next((n for n, fact in enumerate(facts, 1) if fact.text == folded), None)


def _place(db: sqlite3.Connection, ordered: list[str]) -> None:
    for position, fact_id in enumerate(ordered):
        db.execute(
            "UPDATE facts SET position = ? WHERE id = ? AND position != ?",
            (position, fact_id, position),
        )


def _index(facts: list[Fact], fact_id: str) -> int:
    for index, fact in enumerate(facts):
        if fact.id == fact_id:
            return index
    raise NoSuchFact()


def add(db: sqlite3.Connection, now: datetime, text: str) -> Fact:
    """Adds a Fact at the end. FactRefused when its words won't do or the list is full."""
    _write(db)
    words = _checked(text)
    facts = listing(db)
    if len(facts) >= FACTS_MAX:
        raise FactRefused(FULL)
    fact = Fact(id=uuid.uuid4().hex, text=words)
    at = timestamp(now)
    db.execute(
        "INSERT INTO facts (id, text, position, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (fact.id, fact.text, len(facts), at, at),
    )
    return fact


def update(db: sqlite3.Connection, now: datetime, fact_id: str, text: str) -> Fact:
    """Changes a Fact's words, keeping its place."""
    _write(db)
    words = _checked(text)
    _index(listing(db), fact_id)
    db.execute(
        "UPDATE facts SET text = ?, updated_at = ? WHERE id = ?", (words, timestamp(now), fact_id)
    )
    return Fact(id=fact_id, text=words)


def move(db: sqlite3.Connection, fact_id: str, to: int) -> Fact:
    """Moves a Fact to place `to` (0 is the first; past the end is the last)."""
    _write(db)
    facts = listing(db)
    fact = facts.pop(_index(facts, fact_id))
    facts.insert(min(max(to, 0), len(facts)), fact)
    _place(db, [f.id for f in facts])
    return fact


def remove(db: sqlite3.Connection, fact_id: str) -> Fact:
    """Deletes a Fact; the ones after it move up."""
    _write(db)
    facts = listing(db)
    fact = facts.pop(_index(facts, fact_id))
    db.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
    _place(db, [f.id for f in facts])
    return fact


def remove_number(db: sqlite3.Connection, number: int) -> tuple[Fact | None, int]:
    """Deletes fact `number` (from 1), as a chat's `forget fact N` names it. The deleted Fact (or
    None when there's no such number) and how many there were."""
    _write(db)
    facts = listing(db)
    if not 1 <= number <= len(facts):
        return None, len(facts)
    return remove(db, facts[number - 1].id), len(facts)
