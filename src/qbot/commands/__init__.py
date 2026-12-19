"""Chat commands: words the Owner sends on any Surface that the app answers itself, with no Task
and no model (`todo …`, `todos`, …).

**To add one** (an area), write `src/qbot/<area>/chat_commands.py` exporting
`commands = [<(CommandContext, text) -> CommandReply | None>]`. A command returns None for a
message that isn't its own. `run_command` tries every area's commands, by area name, and returns
the first reply. The web chat sends each message to `POST /api/commands` first and starts a Task
only when no command took it; Slack and Telegram call `run_command` with their own surface.
"""

import importlib
import pkgutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from importlib.util import find_spec
from types import ModuleType
from typing import Literal

Surface = Literal["web", "slack", "telegram"]


@dataclass(frozen=True)
class CommandContext:
    """A database connection (in its transaction; a command may write, so begin with a write or
    run it in `qbot.deps.writing`), the clock's now, and the Surface the Owner sent the
    message on."""

    db: sqlite3.Connection
    now: datetime
    surface: Surface


@dataclass(frozen=True)
class SeeAlso:
    """The web UI's place for more ("To-dos", "/todos"), linked under a reply in the web chat."""

    label: str
    path: str


@dataclass(frozen=True)
class CommandReply:
    """What the app answers, as plain text: a Surface never reads it as Markdown or links."""

    text: str
    see: SeeAlso | None = None


type ChatCommand = Callable[[CommandContext, str], CommandReply | None]


def discover_commands(package: ModuleType | None = None) -> tuple[ChatCommand, ...]:
    """Every area's `chat_commands.commands`, under `package` (qbot by default)."""
    if package is None:
        import qbot

        package = qbot
    found: list[ChatCommand] = []
    for module in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        name = f"{package.__name__}.{module.name}.chat_commands"
        if module.ispkg and find_spec(name) is not None:
            commands: object = getattr(importlib.import_module(name), "commands", None)
            if not isinstance(commands, list) or not all(callable(c) for c in commands):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
                raise TypeError(f"{name}.commands must be a list of chat commands.")
            found.extend(commands)  # pyright: ignore[reportUnknownArgumentType]
    return tuple(found)


@cache
def _qbot_commands() -> tuple[ChatCommand, ...]:
    return discover_commands()


def run_command(context: CommandContext, text: str) -> CommandReply | None:
    """The reply of the first command that takes `text`, or None: then it's a Task."""
    for command in _qbot_commands():
        reply = command(context, text)
        if reply is not None:
            return reply
    return None
