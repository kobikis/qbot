"""Full-text search over Notes: SQLite FTS5, with qbot's own words.

A Note's title, text and files (each Attachment's caption and file name, without its extension)
are split into words here, lowercased and without niqqud or accents, and stored in `notes_search`
already split, so FTS5's tokenizer and this module always agree on what a word is. A query never
reaches FTS5 as syntax: it is split the same way and each word quoted.

**Prefixes and plurals** (the lesson of 2026-12-18): Hebrew joins the letters vav, he, bet,
lamed, mem, shin and kaf to the front of a word ("and the questionnaire" is one word) and English
adds plural endings. So each stored word also
stores its `variants`: without up to three leading prefix letters (keeping at least two letters),
and an English plural's singular. A query word matches its own form and its singular, and, when
it starts with prefix letters, its form without them if at least three letters are left (so
"שמן", oil, never becomes "מן", from, and finds every Note with that word).

**Ranking:** FTS5's bm25, a title counting most, then text and files; a match only through a
variant counts least, so an exact word ranks above a prefixed or plural one.

**Seam for Lists (#10):** `index(db, note_id, title=, text=, attachments=)` replaces a Note's
entry; a List indexes its items as its `text`. `remove(db, note_id)` drops it.
"""

import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Sequence

HEBREW_PREFIXES = frozenset("והבלמשכ")
MAX_PREFIX_LETTERS = 3
# The fewest letters a stored word keeps once prefix letters are taken off, and a query word.
MIN_STORED_STEM = 2
MIN_QUERY_STEM = 3
MAX_QUERY_WORDS = 20
# bm25 weights, column by column: title, text, files, variants.
WEIGHTS = (10.0, 4.0, 4.0, 1.0)

_WORD = re.compile(r"[^\W_]+")
_EXTENSION = re.compile(r"\.[^.]*$")


def words(text: str) -> list[str]:
    """The words of `text`: letters and digits, lowercased, without niqqud or accents."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return _WORD.findall(unicodedata.normalize("NFC", plain))


def file_words(name: str) -> list[str]:
    """An Attachment's file name as words: without its extension, split at `_`, `-` and `.`."""
    return words(_EXTENSION.sub("", name))


def _is_hebrew(word: str) -> bool:
    return "֐" <= word[0] <= "׿"


def _without_prefixes(word: str, keep: int) -> list[str]:
    stems: list[str] = []
    stem = word
    for _ in range(MAX_PREFIX_LETTERS):
        if stem[0] not in HEBREW_PREFIXES or len(stem) - 1 < keep:
            break
        stem = stem[1:]
        stems.append(stem)
    return stems


def singular(word: str) -> str:
    """An English plural's singular ("batteries" → "battery", "boxes" → "box"), else the word."""
    if not word.isascii() or not word.isalpha():
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("es") and word[:-2].endswith(("s", "x", "z", "ch", "sh")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def variants(word: str, *, keep: int = MIN_STORED_STEM) -> set[str]:
    """Other forms `word` is found by: without prefix letters, and as a singular."""
    forms: set[str] = set(_without_prefixes(word, keep)) if _is_hebrew(word) else set[str]()
    forms.add(singular(word))
    forms.discard(word)
    return forms


def _joined(found: Iterable[str]) -> str:
    return " ".join(found)


def index(
    db: sqlite3.Connection,
    note_id: str,
    *,
    title: str,
    text: str,
    attachments: Sequence[tuple[str, str]] = (),
) -> None:
    """Replaces the Note's entry in the index. `attachments` are (file name, caption) pairs."""
    title_words = words(title)
    text_words = words(text)
    file_word_list = [
        w for name, caption in attachments for w in (*file_words(name), *words(caption))
    ]
    stored = {*title_words, *text_words, *file_word_list}
    extra = sorted({v for word in stored for v in variants(word)} - stored)
    remove(db, note_id)
    db.execute(
        "INSERT INTO notes_search (rowid, title, text, files, variants) "
        "SELECT seq, ?, ?, ?, ? FROM notes WHERE id = ?",
        (
            _joined(title_words),
            _joined(text_words),
            _joined(dict.fromkeys(file_word_list)),
            _joined(extra),
            note_id,
        ),
    )


def remove(db: sqlite3.Connection, note_id: str) -> None:
    """Drops the Note's entry. Call it before the Note's row is deleted."""
    db.execute(
        "DELETE FROM notes_search WHERE rowid = (SELECT seq FROM notes WHERE id = ?)", (note_id,)
    )


def match_expression(query: str) -> str | None:
    """The FTS5 query for `query`'s words (each quoted, so no syntax gets through), or None."""
    keys: dict[str, None] = {}
    for word in words(query)[:MAX_QUERY_WORDS]:
        if len(word) < 2:
            continue
        keys[word] = None
        for form in variants(word, keep=MIN_QUERY_STEM):
            keys[form] = None
    if not keys:
        return None
    return " OR ".join(f'"{key}"' for key in keys)


def ranked(
    db: sqlite3.Connection, query: str, limit: int, offset: int = 0
) -> tuple[list[str], int]:
    """The ids of the Notes matching `query`, best first (newest first among equals), and how
    many match in all."""
    expression = match_expression(query)
    if expression is None:
        return [], 0
    weights = ", ".join(str(w) for w in WEIGHTS)
    rows = db.execute(
        f"SELECT n.id FROM notes_search AS s JOIN notes AS n ON n.seq = s.rowid "  # noqa: S608
        f"WHERE notes_search MATCH ? ORDER BY bm25(notes_search, {weights}), n.updated_at DESC "
        "LIMIT ? OFFSET ?",
        (expression, limit, offset),
    ).fetchall()
    total = db.execute(
        "SELECT count(*) FROM notes_search WHERE notes_search MATCH ?", (expression,)
    ).fetchone()[0]
    return [row[0] for row in rows], int(total)
