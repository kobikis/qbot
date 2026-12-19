"""The Chat page's API: ask (in a Conversation, or starting one), list a Conversation's Tasks or
the latest ones, and follow one live over SSE."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from qbot.chat_commands import ChatCommandRefused, run_chat_command
from qbot.tasks.files import SentFile, message_files
from qbot.tasks.service import TaskService, TaskView, UnknownConversation

router = APIRouter(prefix="/tasks")

MAX_QUESTION = 20_000
EMPTY = "Ask qbot something first."
NO_SUCH_TASK = "There's no such Task."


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


class CommandReply(BaseModel):
    """The app's own answer to a chat command (`qbot.chat_commands`): no Task was started."""

    reply: str
    open: str | None


@router.post("", status_code=201)
async def ask(
    body: Ask, tasks: TasksDep, request: Request, response: Response
) -> TaskView | CommandReply:
    """Answers a chat command itself (200, no Task); otherwise starts a Task, in the named
    Conversation or a new one, or queues it behind the Conversation's Task at work."""
    text = body.text.strip()
    if text == "":
        raise HTTPException(status_code=400, detail=EMPTY)
    files = message_files(body.files)
    state = request.app.state
    try:
        # In a worker thread: a chat command's writes may wait for SQLite's lock (`qbot.db`).
        command = await run_in_threadpool(run_chat_command, state.database, state.clock, text)
    except ChatCommandRefused as refused:
        raise HTTPException(status_code=400, detail=str(refused)) from None
    if command is not None:
        response.status_code = 200
        return CommandReply(reply=command.text, open=command.open)
    try:
        return await tasks.start(text, conversation_id=body.conversation, files=files)
    except UnknownConversation as unknown:
        raise HTTPException(status_code=404, detail=str(unknown)) from None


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
