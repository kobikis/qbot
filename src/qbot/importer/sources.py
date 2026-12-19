"""Where software-factory keeps the Assistant's data, and how the import reads it: read-only,
field by field, taking only what qbot keeps.

Nothing here writes to software-factory's folders. A line or field that isn't what software-factory
writes is left out, never guessed at. Only named fields are read, so a secret that somehow sits in
a source file (a token beside a connection, an API key in a line) never reaches qbot.
"""

import json
import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast


def _home() -> Path:
    return Path.home()


@dataclass(frozen=True)
class Sources:
    """software-factory's folders the import reads. The defaults are where software-factory keeps
    them on the Owner's Mac; tests and the Owner may point elsewhere."""

    assistant: Path = field(
        default_factory=lambda: _home() / ".local" / "share" / "software-factory" / "assistant"
    )
    """The Assistant's data folder: `notes/`, `facts/`, `memory/`."""
    checkpoint: Path = field(
        default_factory=lambda: (
            _home() / ".local" / "share" / "software-factory" / "state" / "foreman.json"
        )
    )
    """The Foreman's checkpoint: to-dos, schedules, watches and MCP connections."""
    skills: Path = field(default_factory=lambda: _home() / "factory-brain" / "skills" / "assistant")
    """The Brain's Assistant skills: `<name>.json` manifests beside `<name>/` folders."""


type Fields = dict[str, Any]


@dataclass(frozen=True)
class Lines:
    """A JSON-lines file's objects, and how many lines weren't one."""

    entries: list[Fields]
    unreadable: int
    found: bool


def jsonl(path: Path) -> Lines:
    """Each JSON object in a JSON-lines file, oldest first, as software-factory's jsonl-store
    reads it: a missing file is empty, a blank line is nothing."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Lines([], 0, found=False)
    entries: list[Fields] = []
    unreadable = 0
    for line in text.split("\n"):
        if line.strip() == "":
            continue
        try:
            value: Any = json.loads(line)
        except ValueError:
            unreadable += 1
            continue
        if isinstance(value, dict):
            entries.append(cast(Fields, value))
        else:
            unreadable += 1
    return Lines(entries, unreadable, found=True)


class Unreadable(Exception):
    """A source file is there but can't be read as what software-factory writes."""


def checkpoint(path: Path) -> Fields | None:
    """The Foreman's checkpoint, or None when there's no file. Raises `Unreadable`."""
    try:
        value: Any = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise Unreadable(f"{path} isn't a checkpoint qbot can read ({error}).") from None
    # With fakes in software-factory's world (canned agents, the fake tracker…) the Foreman saves
    # `{checkpoint, fakeWorld}`; the Owner's data is the inner checkpoint either way.
    if isinstance(value, dict) and "checkpoint" in value and "version" not in value:
        value = cast(Fields, value)["checkpoint"]
    if not isinstance(value, dict) or cast(Fields, value).get("version") != 1:
        raise Unreadable(f"{path} isn't a version 1 checkpoint of software-factory's Foreman.")
    return cast(Fields, value)


def objects(value: Any) -> Iterator[Fields]:
    """The objects in a JSON list; anything else in it is left out."""
    if isinstance(value, list):
        for item in cast(list[Any], value):
            if isinstance(item, dict):
                yield cast(Fields, item)


def section(saved: Fields | None, key: str, items: str) -> list[Fields]:
    """`saved[key][items]`, the list a checkpoint's part keeps (`todos.todos`…)."""
    part: Any = None if saved is None else saved.get(key)
    return list(objects(cast(Fields, part).get(items))) if isinstance(part, dict) else []


def text(fields: Fields, key: str) -> str | None:
    value = fields.get(key)
    return value if isinstance(value, str) else None


def number(fields: Fields, key: str) -> float | None:
    value = fields.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None
