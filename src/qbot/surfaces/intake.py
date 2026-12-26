"""The Owner's message, on every Surface: whether it is a Note, a chat command, the answer to a
Question or a Task (qbot#135). A Surface first settles that the message is the Owner's, then hands
it to `Intake.take`, which does it and returns what happened, as data; the Surface says so in its
own way, with its own buttons.

The order, which is the rule:

1. **`note …`** saves a Note with the message's files.
2. **A chat command** is answered by the app, with no model. No file is read for one.
3. **What the Owner recorded** is heard, and its words are the question. They are never a command
   or a Note: a word heard wrong mustn't change anything by itself.
4. In a Conversation whose Task waits on **a Question**, a message with no files answers it.
5. Anything else is **a Task**.

The files, and the Conversation a message is in, are the Surface's to find (`Sent`), and are asked
for only when they are needed. Nothing here knows a Surface."""

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from qbot.agent.protocol import MessageFile
from qbot.chat_commands import ChatCommandRefused, run_chat_command
from qbot.db import Database
from qbot.deps import Clock
from qbot.hearing.hearing import CantHear, Ears
from qbot.inbox.store import DecisionRefused
from qbot.lists import chat as list_chat
from qbot.lists.items import ListCommand, parse_list_command
from qbot.notes.files import MAX_BYTES, plain_name, type_problem
from qbot.questions.answers import answer_message
from qbot.skills.drafts import SaveAsSkill, parse_save_as_skill
from qbot.surfaces import actions
from qbot.surfaces.words import (
    FILES_ONLY,
    audio_only,
    heard_words,
    parse_chat_note,
    spoken_message,
)
from qbot.tasks.files import FileBytes, FilesRefused, checked_files
from qbot.tasks.service import TaskService, TaskView, UnknownConversation
from qbot.todos.store import TodoView
from qbot.todos.words import is_todo_list

# As the title of a Note with no words names them.
SURFACE_NAMES = {"web": "web chat", "slack": "Slack", "telegram": "Telegram"}


# --- What a Surface hands over ---


class CantRead(Exception):
    """Why a message's files can't be read, in the Owner's words."""


@dataclass(frozen=True)
class FileOnMessage:
    """A file on the message, before it is read."""

    name: str
    mime_type: str
    read: Callable[[int], Awaitable[bytes]]
    """Its bytes; the number is how many the message has left. Raises `CantRead`."""
    recorded: bool = False
    """The Owner recorded it here: its words are theirs."""


@dataclass(frozen=True)
class InConversation:
    """The Conversation a message is in (None: it starts one), and the Question it replies to, if
    the Surface can tell (`Sent.conversation`)."""

    id: str | None
    question_id: str | None = None


class Sent(Protocol):
    """One message on its Surface: what is asked of it, each only once it is needed."""

    async def files(self) -> Sequence[FileOnMessage]:
        """What is on the message, not read yet. Raises `CantRead`."""
        ...

    async def listening(self) -> None:
        """qbot is about to listen to its recordings."""
        ...

    async def heard(self, words: str) -> None:
        """What qbot heard, or why it couldn't, to show in place of `listening`'s words."""
        ...

    async def conversation(self) -> InConversation: ...


@dataclass(frozen=True)
class OwnerMessage:
    text: str
    surface: Literal["web", "slack", "telegram"]
    sent: Sent
    has_files: bool
    start_new_if_gone: bool
    """Its Conversation was deleted meanwhile: start a new one, or say so
    (`ConversationGone`)."""
    thread: str | None = None
    """Where a Schedule or Watch asked for here answers (`ChatCommandContext.thread`)."""
    private_thread: str | None = None
    """Where its Proposal is shown (`ChatCommandContext.private_thread`)."""
    only_a_command: bool = False
    """If its words aren't a Note or a command, do nothing (`NoSuchCommand`)."""
    model: str | None = None
    """The Claude model picked for its Task."""
    then: Callable[[sqlite3.Connection, str], None] | None = None
    """Written with the Task it starts (`TaskService.start`)."""


# --- What happened ---


@dataclass(frozen=True)
class NoteSaved:
    """`note …`: `words` say how it went."""

    words: str
    note_id: str | None
    """None when it couldn't be saved."""


@dataclass(frozen=True)
class SkillAsked:
    """`save as skill`: nothing is done yet, since only the Surface knows which answer is meant."""

    asked: SaveAsSkill


@dataclass(frozen=True)
class TodosListed:
    open: list[TodoView]


@dataclass(frozen=True)
class ListAnswered:
    """A List command: what it did, was refused, or asks (`reply.confirm_delete`)."""

    reply: list_chat.ListReply


@dataclass(frozen=True)
class CommandAnswered:
    words: str
    open: str | None
    """A page of the web UI that shows what the command did."""


@dataclass(frozen=True)
class CommandRefused:
    words: str


@dataclass(frozen=True)
class NoSuchCommand:
    pass


@dataclass(frozen=True)
class FilesNotTaken:
    """The message's files stop it: nothing was done."""

    words: str
    why: Literal["unread", "audio", "unfit"]
    """They couldn't be read; they are audio qbot doesn't listen to; or a Task can't take them."""
    status: int
    """The HTTP status that says so."""


@dataclass(frozen=True)
class NotHeard:
    """A recording couldn't be heard, which `Sent.heard` was told: nothing was done."""


@dataclass(frozen=True)
class QuestionAnswered:
    task_id: str
    """The Task that asked, which goes on."""


@dataclass(frozen=True)
class AnswerRefused:
    words: str


@dataclass(frozen=True)
class ConversationGone:
    words: str


@dataclass(frozen=True)
class TaskStarted:
    task: TaskView


type CommandDone = SkillAsked | TodosListed | ListAnswered | CommandAnswered | CommandRefused
type Happened = (
    NoteSaved
    | CommandDone
    | NoSuchCommand
    | FilesNotTaken
    | NotHeard
    | QuestionAnswered
    | AnswerRefused
    | ConversationGone
    | TaskStarted
)


def files_unused(message: OwnerMessage, happened: Happened) -> bool:
    """The message had files and its words were a chat command, which takes none: the Surface says
    so (`words.FILES_UNUSED`), rather than drop them silently."""
    command = SkillAsked | TodosListed | ListAnswered | CommandAnswered | CommandRefused
    return message.has_files and isinstance(happened, command)


class Intake:
    def __init__(
        self,
        *,
        database: Database,
        tasks: TaskService,
        clock: Clock,
        hearing: Ears,
        data_dir: Path,
    ) -> None:
        self._database = database
        self._tasks = tasks
        self._clock = clock
        self._hearing = hearing
        self._data_dir = data_dir

    async def take(self, message: OwnerMessage) -> Happened:
        """Does what the Owner's message asks. Its words, or its files, aren't both missing."""
        note = parse_chat_note(message.text, SURFACE_NAMES[message.surface], self._clock())
        try:
            if note is not None:
                return await self._save_note(message, note)
            command = await self._command(message)
            if command is not None:
                return command
            if message.only_a_command:
                return NoSuchCommand()
            return await self._ask(message)
        except CantRead as why:
            return FilesNotTaken(str(why), "unread", 422)
        except FilesRefused as refused:
            return FilesNotTaken(refused.words, "unfit", refused.status)

    async def _save_note(self, message: OwnerMessage, note: tuple[str, str]) -> NoteSaved:
        """A file that can't be read stops the Note; one a Note can't hold is named."""
        read = await self._read(await self._files(message))
        held = [(file.name, file.mime_type, file.data) for file in read]
        saved = await actions.save_note(self._database, self._data_dir, self._clock, note, held)
        return NoteSaved(saved.words, saved.id)

    async def _command(self, message: OwnerMessage) -> CommandDone | None:
        text = message.text
        if (asked := parse_save_as_skill(text)) is not None:
            return SkillAsked(asked)
        if is_todo_list(text):
            return TodosListed(await actions.open_todos(self._database, self._clock))
        if (command := parse_list_command(text)) is not None:
            return ListAnswered(await asyncio.to_thread(self._list, command))
        try:
            # In a worker thread: a command's writes may wait for SQLite's lock (`qbot.db`).
            reply = await asyncio.to_thread(
                run_chat_command,
                self._database,
                self._clock,
                text,
                message.surface,
                message.thread,
                message.private_thread,
            )
        except ChatCommandRefused as refused:
            return CommandRefused(str(refused))
        return None if reply is None else CommandAnswered(reply.text, reply.open)

    def _list(self, command: ListCommand) -> list_chat.ListReply:
        with self._database.connect() as db:
            return list_chat.answer(db, self._clock(), command)

    async def _ask(self, message: OwnerMessage) -> Happened:
        text = message.text
        files: list[MessageFile] = []
        if message.has_files:
            sent = await self._files(message)
            recordings = [file for file in sent if file.recorded]
            others = [file for file in sent if not file.recorded]
            cant = None if recordings else audio_only(text, [file.mime_type for file in others])
            if cant is not None:
                return FilesNotTaken(cant, "audio", 415)
            files = await self._task_files(others)
            if recordings:
                heard = await self._listen(message.sent, recordings)
                if heard is None:
                    return NotHeard()
                text = spoken_message(text, heard)
            text = text or FILES_ONLY
        where = await message.sent.conversation()
        if not files:
            try:
                answered = await answer_message(
                    self._database,
                    self._tasks,
                    self._clock,
                    where.id,
                    text,
                    question_id=where.question_id,
                )
            except DecisionRefused as refused:
                return AnswerRefused(str(refused))
            if answered is not None:
                return QuestionAnswered(answered.task_id)
        try:
            task = await self._start(message, text, files, where.id)
        except UnknownConversation as gone:
            if not message.start_new_if_gone:
                return ConversationGone(str(gone))
            task = await self._start(message, text, files, None)
        return TaskStarted(task)

    async def _start(
        self, message: OwnerMessage, text: str, files: list[MessageFile], conversation: str | None
    ) -> TaskView:
        return await self._tasks.start(
            text, files, conversation_id=conversation, model=message.model, then=message.then
        )

    async def _listen(self, sent: Sent, recordings: list[FileOnMessage]) -> list[str] | None:
        """What the recordings say, shown to the Owner so they see a word qbot got wrong. None
        when one can't be heard, which is said instead."""
        read = await self._read(recordings)
        await sent.listening()
        heard: list[str] = []
        try:
            for file in read:
                heard.append((await self._hearing.hear(file.data)).text)
        except CantHear as why:
            await sent.heard(str(why))
            return None
        await sent.heard(heard_words("\n\n".join(heard)))
        return heard

    @staticmethod
    async def _files(message: OwnerMessage) -> Sequence[FileOnMessage]:
        return await message.sent.files() if message.has_files else ()

    async def _task_files(self, files: list[FileOnMessage]) -> list[MessageFile]:
        for file in files:
            # Refused by its type before it is read; its size is counted as it is.
            refusal = type_problem(plain_name(file.name), file.mime_type, 0)
            if refusal is not None:
                raise FilesRefused(415, refusal)
        read = await self._read(files)
        return await asyncio.to_thread(checked_files, read)

    @staticmethod
    async def _read(files: Sequence[FileOnMessage]) -> list[FileBytes]:
        read: list[FileBytes] = []
        left = MAX_BYTES
        for file in files:
            data = await file.read(left)
            left -= len(data)
            read.append(FileBytes(file.name, file.mime_type, data))
        return read
