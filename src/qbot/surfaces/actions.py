"""What the Owner's buttons and words on Slack or Telegram do, the same on both: decide a
Proposal or a Skill offer, change a to-do, tick or delete a List, save an answer as a Skill.

Each returns what changed, or raises `ActionRefused` with the Owner's words. Call them on the
event loop: their database work runs in a worker thread (qbot's one rule for the database), and
a decision that lets a Task go on starts it (`TaskService.after_decision`) as the Inbox page's
does.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.gateway.tools import Choice
from qbot.inbox import store as inbox
from qbot.inbox.store import ProposalView
from qbot.lists import chat as list_chat
from qbot.lists import store as lists
from qbot.lists.items import ListRefused, Toggle
from qbot.mcp.refused import McpRefused
from qbot.notes.store import Note, NoteError, Notes
from qbot.skills import proposals as skills
from qbot.skills.drafts import SaveAsSkill
from qbot.surfaces.words import note_saved
from qbot.tasks.service import TaskService, TaskView
from qbot.todos import store as todos
from qbot.todos.store import Change, NoSuchTodo, TodoRefused, TodoView

NOT_OURS = "That button isn't one of qbot's."


class ActionRefused(Exception):
    """Why it couldn't be done, in the Owner's words."""


async def decide_proposal(
    database: Database,
    tasks: TaskService,
    clock: Clock,
    proposal_id: str,
    *,
    approve: bool,
    choice: Choice = "approve",
    answer: int | None = None,
) -> ProposalView:
    """Approve (with the kind's `approve` or `second` button) or Reject. A chat can't edit a
    Proposal's text (that's the web Inbox's), so it runs as the agent wrote it. `answer` answers a
    Question with the suggested answer at that place."""

    def decide() -> ProposalView:
        with database.connect() as db:
            text = None if answer is None else inbox.suggested(db, proposal_id, answer)
            return inbox.decide(
                db,
                proposal_id,
                approve=approve,
                now=timestamp(clock()),
                choice=choice,
                text=text,
            )

    try:
        view = await asyncio.to_thread(decide)
    except LookupError:
        raise ActionRefused(inbox.NO_SUCH_PROPOSAL) from None
    except (inbox.AlreadyDecided, inbox.DecisionRefused) as refused:
        raise ActionRefused(str(refused)) from None
    if view.taskId is not None:
        await tasks.after_decision(view.taskId)
    return view


class Switches(Protocol):
    """What "Always allow" needs of `qbot.mcp.service.McpConnections` (`app.state.mcp`)."""

    async def always_allow[T](
        self, tool_name: str, binding: str, approve: Callable[[Any], T]
    ) -> T: ...


async def always_allow(
    database: Database, tasks: TaskService, clock: Clock, mcp: Switches, proposal_id: str
) -> ProposalView:
    """Approves a call to a connection's read, and sets that tool On from now on: both, or
    neither."""

    def call() -> tuple[str, str]:
        with database.connect() as db:
            return inbox.always_call(db, proposal_id)

    def approve(db: Any) -> ProposalView:
        return inbox.decide(db, proposal_id, approve=True, now=timestamp(clock()), always=True)

    try:
        tool, binding = await asyncio.to_thread(call)
        view = await mcp.always_allow(tool, binding, approve)
    except LookupError:
        raise ActionRefused(inbox.NO_SUCH_PROPOSAL) from None
    except (inbox.AlreadyDecided, inbox.DecisionRefused, McpRefused) as refused:
        raise ActionRefused(str(refused)) from None
    if view.taskId is not None:
        await tasks.after_decision(view.taskId)
    return view


@dataclass(frozen=True)
class OfferDecided:
    offer: skills.OfferView
    draft: TaskView | None
    """Draft it: the Task that drafts the Skill."""


async def decide_offer(
    database: Database, tasks: TaskService, clock: Clock, offer_id: str, *, accept: bool
) -> OfferDecided:
    try:
        decided = await skills.decide_offer(database, tasks, clock(), offer_id, accept=accept)
    except skills.OfferRefused as refused:
        raise ActionRefused(str(refused)) from None
    return OfferDecided(offer=decided.offer, draft=decided.task)


async def change_todo(database: Database, clock: Clock, todo_id: str, what: Change) -> TodoView:
    def change() -> TodoView:
        with database.connect() as db:
            return todos.change(db, clock(), todo_id, what)

    try:
        return await asyncio.to_thread(change)
    except NoSuchTodo:
        raise ActionRefused(todos.NO_SUCH_TODO) from None
    except TodoRefused as refused:
        raise ActionRefused(str(refused)) from None


def todo_changed_words(todo: TodoView) -> str:
    """What a to-do button did: "Done: pay rent", "Snoozed until 2026-12-20: pay rent"."""
    if todo.status == "done":
        return f"Done: {todo.text}"
    return (
        todo.text
        if todo.snoozedUntil is None
        else f"Snoozed until {todo.snoozedUntil}: {todo.text}"
    )


async def open_todos(database: Database, clock: Clock) -> list[TodoView]:
    """The open to-dos `todos` shows, overdue first."""

    def listing() -> list[TodoView]:
        with database.connect() as db:
            return todos.listing(db, clock()).open

    return await asyncio.to_thread(listing)


async def tick_list_item(database: Database, clock: Clock, list_id: str, item_id: str) -> Note:
    def tick() -> Note:
        with database.connect() as db:
            lists.write_first(db)
            return lists.change(db, clock(), list_id, Toggle(item_id))

    try:
        return await asyncio.to_thread(tick)
    except ListRefused as refused:
        raise ActionRefused(refused.words) from None


async def delete_list(database: Database, list_id: str, *, delete: bool) -> str:
    """Delete or Keep after `list delete`: the words to show in place of the question."""

    def decide() -> str:
        with database.connect() as db:
            lists.write_first(db)
            title = lists.get(db, list_id).title
            return list_chat.delete_list(db, list_id) if delete else list_chat.kept_words(title)

    try:
        return await asyncio.to_thread(decide)
    except ListRefused as refused:
        raise ActionRefused(refused.words) from None


async def save_as_skill(
    database: Database, tasks: TaskService, conversation_id: str | None, asked: SaveAsSkill
) -> TaskView | None:
    """`save as skill [name]` in a Conversation: starts a Task drafting a Skill from its latest
    answer. None when the Conversation has no answer to save."""
    if asked.error is not None:
        raise ActionRefused(asked.error)
    if conversation_id is None:
        return None

    def latest() -> TaskView | None:
        answered = [task for task in tasks.conversation(conversation_id) if task.status == "done"]
        with database.connect() as db:
            answered = [task for task in answered if skills.draft_of(db, task.id) is None]
        return answered[-1] if answered else None

    source = await asyncio.to_thread(latest)
    if source is None:
        return None
    try:
        return await skills.save_as_skill(database, tasks, task_id=source.id, name=asked.name)
    except skills.SaveRefused as refused:
        raise ActionRefused(str(refused)) from None


@dataclass(frozen=True)
class SavedNote:
    words: str
    """What to answer."""
    id: str | None
    """The Note; None when it couldn't be saved."""


async def save_note(
    database: Database,
    data_dir: Path,
    clock: Clock,
    note: tuple[str, str],
    files: Sequence[tuple[str, str, bytes]] = (),
) -> SavedNote:
    """`note …` (`qbot.surfaces.words.parse_chat_note`): saves the Note with the message's files
    (each a name, a type and its bytes), starting no Task. What to answer names each file the
    Note doesn't hold."""
    notes = Notes(database, data_dir, clock)
    title, text = note
    try:
        saved = await asyncio.to_thread(notes.create, title, text)
    except NoteError as refused:
        return SavedNote(f"Couldn't save the note: {refused.words}", None)
    reply = note_saved(saved.title)
    for name, mime_type, data in files:
        try:
            await asyncio.to_thread(notes.attach, saved.id, name, mime_type, data)
        except NoteError as refused:
            reply += f"\nIt doesn't hold {name}: {refused.words}"
    return SavedNote(reply, saved.id)
