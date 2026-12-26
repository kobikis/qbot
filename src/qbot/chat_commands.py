"""Chat commands: words to qbot that the app answers itself, with no model, such as
`schedule every monday 8:00 …` or `schedules`. The model never sees them, so it can't be talked
into running one, and nothing it writes or reads is ever taken as one (ADR-0002).

**To add one** (an area such as watches), write `src/qbot/<area>/chat_commands.py`:

    def _watches(ctx: ChatCommandContext, text: str) -> ChatReply | None:
        if text.strip().lower() != "watches":
            return None                              # not this command: the next one is asked
        return ChatReply(text=..., open="/watches")

    commands = [_watches]

`run_chat_command` asks every area's commands in turn (no shared list); the first that answers
wins. A command refuses by raising `ChatCommandRefused` with the Owner's words.
`qbot.surfaces.intake` calls it for every Surface. The commands a Surface answers with buttons of
its own (`todos`, `list …`, `lists`, `save as skill`) aren't here: intake returns those as data.
"""

import importlib
import pkgutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from importlib.util import find_spec
from typing import Literal

from qbot.db import Database
from qbot.deps import Clock


class ChatCommandRefused(Exception):
    """The words were the command's, but it can't do them: the message says why."""


@dataclass(frozen=True)
class ChatCommandContext:
    db: sqlite3.Connection
    clock: Clock
    surface: Literal["web", "slack", "telegram"]
    thread: str | None = None
    """Where on the Surface the words came from, for what answers there later (a Schedule's
    runs): `"<surface>:<place>"` (`qbot.surfaces.places.schedule_thread`), say "telegram:<chat
    id>" or "slack:<channel and thread>"; None on the web."""
    private_thread: str | None = None
    """Where on the Surface only the Owner reads: where a Proposal the command opens is shown with
    its buttons, besides the Inbox. None on the web, and on Telegram, which shows them all."""


@dataclass(frozen=True)
class ChatReply:
    text: str
    """The app's answer, in Markdown."""
    open: str | None = None
    """A page of the web UI that shows what the command did, e.g. "/schedules"."""


type ChatCommand = Callable[[ChatCommandContext, str], ChatReply | None]


@cache
def _commands() -> list[ChatCommand]:
    import qbot

    found: list[ChatCommand] = []
    for module in sorted(pkgutil.iter_modules(qbot.__path__), key=lambda m: m.name):
        name = f"qbot.{module.name}.chat_commands"
        if module.ispkg and find_spec(name) is not None:
            found.extend(importlib.import_module(name).commands)
    return found


def run_chat_command(
    database: Database,
    clock: Clock,
    text: str,
    surface: Literal["web", "slack", "telegram"] = "web",
    thread: str | None = None,
    private_thread: str | None = None,
) -> ChatReply | None:
    """The app's reply when `text` is a chat command; None when it is a request for a Task."""
    with database.connect() as db:
        context = ChatCommandContext(
            db=db, clock=clock, surface=surface, thread=thread, private_thread=private_thread
        )
        for command in _commands():
            reply = command(context, text)
            if reply is not None:
                return reply
    return None
