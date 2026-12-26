"""The Chat page's API: ask (in a Conversation, or starting one), list a Conversation's Tasks or
the latest ones, and follow one live over SSE."""

import sqlite3
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from qbot.conversations import store as conversations
from qbot.lists.web_reply import page_of
from qbot.model.catalog import claude_model_problem
from qbot.notes.pages import note_page
from qbot.surfaces.intake import (
    AnswerRefused,
    CommandAnswered,
    CommandRefused,
    ConversationGone,
    FileOnMessage,
    FilesNotTaken,
    Happened,
    InConversation,
    Intake,
    ListAnswered,
    NoteSaved,
    OwnerMessage,
    QuestionAnswered,
    SkillAsked,
    TaskStarted,
    TodosListed,
    files_unused,
)
from qbot.surfaces.words import FILES_UNUSED
from qbot.tasks.files import FileBytes, SentFile, decoded
from qbot.tasks.service import TaskService, TaskView, UnknownConversation
from qbot.todos.chat_commands import PAGE as TODOS
from qbot.todos.chat_commands import list_words

router = APIRouter(prefix="/tasks")

MAX_QUESTION = 20_000
EMPTY = "Ask qbot something first."
NO_SUCH_TASK = "There's no such Task."
# `save as skill` typed here: the web saves an answer with the button under it.
SAVE_AS_SKILL = "To save an answer as a Skill, press Save as skill under it."


def get_tasks(request: Request) -> TaskService:
    return request.app.state.tasks


TasksDep = Annotated[TaskService, Depends(get_tasks)]


ConversationId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


class Ask(BaseModel):
    text: Annotated[str, Field(max_length=MAX_QUESTION)]
    # The Conversation it follows on from; missing, it starts a new one.
    conversation: ConversationId | None = None
    # Attachments on the message: they reach this Task only (qbot.tasks.files).
    files: list[SentFile] = Field(default_factory=list[SentFile], max_length=100)
    # The Chat page's model picker: "auto" or a Claude model's id, remembered for the
    # Conversation. Missing (another client), qbot picks as for "auto" and remembers nothing.
    model: Annotated[str, Field(max_length=100)] | None = None


class CommandReply(BaseModel):
    """The app's own answer to a chat command (`qbot.chat_commands`): no Task was started."""

    reply: str
    open: str | None
    # What else to say of it, if anything: the message's files weren't used, say.
    notice: str | None = Field(default=None, exclude_if=lambda notice: notice is None)


class _FromWeb:
    """A message from the Chat page (`qbot.surfaces.intake.Sent`), whose files came with it. Its
    Record button puts words in the box, so no file is a recording."""

    def __init__(self, files: list[FileBytes], conversation: str | None) -> None:
        self._files = files
        self._conversation = conversation

    async def files(self) -> list[FileOnMessage]:
        def on_message(file: FileBytes) -> FileOnMessage:
            async def read(_: int) -> bytes:
                return file.data

            return FileOnMessage(file.name, file.mime_type, read)

        return [on_message(file) for file in self._files]

    async def listening(self) -> None: ...

    async def heard(self, words: str) -> None: ...

    async def conversation(self) -> InConversation:
        return InConversation(self._conversation)


@router.post("", status_code=201)
async def ask(
    body: Ask, tasks: TasksDep, request: Request, response: Response
) -> TaskView | CommandReply:
    """Saves a Note (`note …`) or answers a chat command itself (200, no Task). In a Conversation
    whose Task waits on a Question, a message with no files is its answer (200, that Task).
    Otherwise starts a Task, in the named Conversation or a new one, or queues it behind the
    Conversation's Task at work."""
    text = body.text.strip()
    if text == "":
        raise HTTPException(status_code=400, detail=EMPTY)
    picked = None if body.model in (None, "auto") else body.model
    if picked is not None and (refused := claude_model_problem(picked)) is not None:
        raise HTTPException(status_code=400, detail=refused)
    files = decoded(body.files)
    state = request.app.state

    def remember(db: sqlite3.Connection, task_id: str) -> None:
        conversation_id = conversations.of_task(db, task_id)
        if conversation_id is not None:
            conversations.remember_model_choice(db, conversation_id, picked)

    intake = Intake(
        database=state.database,
        tasks=tasks,
        clock=state.clock,
        hearing=state.hearing,
        data_dir=state.settings.data_dir,
    )
    message = OwnerMessage(
        text=text,
        surface="web",
        sent=_FromWeb(files, body.conversation),
        has_files=bool(files),
        start_new_if_gone=False,
        model=picked,
        then=None if body.model is None else remember,
    )
    happened = await intake.take(message)
    if isinstance(happened, TaskStarted):
        return happened.task
    response.status_code = 200
    if isinstance(happened, QuestionAnswered):
        return existing_task(happened.task_id, tasks)
    reply = _reply(happened)
    if files_unused(message, happened):
        reply.notice = FILES_UNUSED
    return reply


def _reply(happened: Happened) -> CommandReply:
    """What the app answers itself, or the refusal, in words."""
    match happened:
        case CommandAnswered(words, page):
            return CommandReply(reply=words, open=page)
        case TodosListed(open_):
            return CommandReply(reply=list_words(open_), open=TODOS)
        case ListAnswered(_, reply) if not reply.refused:
            return CommandReply(reply=reply.text, open=page_of(reply))
        case NoteSaved(words, note_id) if note_id is not None:
            saved, _, not_held = words.partition("\n")
            return CommandReply(reply=saved, open=note_page(note_id), notice=not_held or None)
        case SkillAsked():
            return CommandReply(reply=SAVE_AS_SKILL, open=None)
        case ListAnswered(_, reply):
            raise HTTPException(status_code=400, detail=reply.text)
        case NoteSaved(words) | CommandRefused(words) | AnswerRefused(words):
            raise HTTPException(status_code=400, detail=words)
        case FilesNotTaken(words, _, status):
            raise HTTPException(status_code=status, detail=words)
        case ConversationGone(words):
            raise HTTPException(status_code=404, detail=words)
        case _:
            raise AssertionError(f"The web chat has no words for {happened!r}")


@router.get("")
def latest(
    tasks: TasksDep,
    conversation: Annotated[
        str | None, Query(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    ] = None,
) -> list[TaskView]:
    """The latest Tasks, oldest first; with `conversation`, that Conversation's, waiting ones
    too, in the order they were sent."""
    if conversation is None:
        return tasks.recent()
    try:
        return tasks.conversation(conversation)
    except UnknownConversation as unknown:
        raise HTTPException(status_code=404, detail=str(unknown)) from None


def existing_task(task_id: str, tasks: TasksDep) -> TaskView:
    view = tasks.get(task_id)
    if view is None:
        raise HTTPException(status_code=404, detail=NO_SUCH_TASK)
    return view


TaskDep = Annotated[TaskView, Depends(existing_task)]


@router.get("/{task_id}")
def one(task: TaskDep) -> TaskView:
    return task


@router.get("/{task_id}/events", response_class=EventSourceResponse)
async def follow(task: TaskDep, tasks: TasksDep) -> AsyncIterator[ServerSentEvent]:
    """The Task as it now stands, then again each time it changes, until it ends."""
    async for view in tasks.watch(task.id):
        yield ServerSentEvent(data=view.model_dump(), event="task")
