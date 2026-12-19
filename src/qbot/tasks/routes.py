"""The Chat page's API: ask, list the latest Tasks, and follow one live over SSE."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from qbot.chat_commands import ChatCommandRefused, run_chat_command
from qbot.tasks.files import SentFile, message_files
from qbot.tasks.service import TaskService, TaskView

router = APIRouter(prefix="/tasks")

MAX_QUESTION = 20_000
EMPTY = "Ask qbot something first."
NO_SUCH_TASK = "There's no such Task."


def get_tasks(request: Request) -> TaskService:
    return request.app.state.tasks


TasksDep = Annotated[TaskService, Depends(get_tasks)]


class Ask(BaseModel):
    text: Annotated[str, Field(max_length=MAX_QUESTION)]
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
    return await tasks.start(text, files=files)


@router.get("")
def latest(tasks: TasksDep) -> list[TaskView]:
    return tasks.recent()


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
