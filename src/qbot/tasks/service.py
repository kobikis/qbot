"""Tasks: one request to qbot and its answer. The app starts the agent for it, reads its progress
as it comes, keeps it in the database, and tells whoever watches (the Chat page, over SSE).

Every Task belongs to a Conversation (`qbot.conversations`), whose id is the agent's thread. A
message sent while a Task of its Conversation works is queued, and starts when that one ends.
"""

import asyncio
import json
import logging
import sqlite3
import uuid
from collections.abc import AsyncIterator
from typing import Any, Literal

from pydantic import BaseModel

from qbot.agent.protocol import (
    AnswerEvent,
    FailedEvent,
    ModelChoice,
    PlanEvent,
    StepEvent,
    TaskRequest,
)
from qbot.conversations import store as conversations
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.gateway import Gateway
from qbot.tasks import events
from qbot.tasks.context import context_tokens
from qbot.tasks.prompt import DEFAULT_MODEL, system_prompt
from qbot.tasks.runner import AgentRunner, AgentUnavailable

log = logging.getLogger("qbot.tasks")

NO_ANSWER = "qbot's agent stopped without an answer. Ask again."
RESTARTED = "qbot restarted before this Task finished. Ask again."
UNKNOWN_CONVERSATION = "That conversation isn't there any more: start a new chat."

Status = Literal["queued", "working", "done", "failed"]


class UnknownConversation(LookupError):
    """The message names a Conversation qbot doesn't have."""


class Step(BaseModel):
    at: str
    text: str


class PlanStep(BaseModel):
    text: str
    status: Literal["pending", "in_progress", "completed"]


class TaskView(BaseModel):
    id: str
    conversationId: str | None
    text: str
    status: Status
    startedAt: str
    endedAt: str | None
    answer: str | None
    failure: str | None
    steps: list[Step]
    stepCount: int
    plan: list[PlanStep]
    lines: list[str]


def _view(row: Any, conversation_id: str | None) -> TaskView:
    return TaskView(
        id=row["id"],
        conversationId=conversation_id,
        text=row["text"],
        status=row["status"],
        startedAt=row["started_at"],
        endedAt=row["ended_at"],
        answer=row["answer"],
        failure=row["failure"],
        steps=json.loads(row["steps"]),
        stepCount=row["step_count"],
        plan=json.loads(row["plan"]),
        lines=json.loads(row["lines"]),
    )


def _queued_view(queued: conversations.Queued) -> TaskView:
    """A message waiting its turn: as a Task that hasn't started, sent at `startedAt`."""
    return TaskView(
        id=queued.id,
        conversationId=queued.conversation_id,
        text=queued.text,
        status="queued",
        startedAt=queued.queued_at,
        endedAt=None,
        answer=None,
        failure=None,
        steps=[],
        stepCount=0,
        plan=[],
        lines=[],
    )


class TaskService:
    def __init__(
        self,
        *,
        database: Database,
        clock: Clock,
        gateway: Gateway,
        runner: AgentRunner,
        model: ModelChoice | None = None,
    ) -> None:
        self._database = database
        self._clock = clock
        self._gateway = gateway
        self._runner = runner
        self._model = model or ModelChoice(provider="anthropic", name=DEFAULT_MODEL)
        self._changed: dict[str, asyncio.Event] = {}
        self._running: set[asyncio.Task[None]] = set()
        self._closing = False

    def fail_unfinished(self) -> None:
        """At start: a Task the last run of the app left working can't finish now."""
        with self._database.connect() as db:
            db.execute(
                "UPDATE tasks SET status = 'failed', failure = ?, ended_at = ? "
                "WHERE status = 'working'",
                (RESTARTED, timestamp(self._clock())),
            )

    def start(self, text: str, *, conversation_id: str | None = None) -> TaskView:
        """A Task for `text` (call it on the event loop), in Conversation `conversation_id`, or
        in a new one. It starts now, working, unless a Task of that Conversation is working or
        waiting: then it is queued behind them. Raises `UnknownConversation`."""
        task_id = uuid.uuid4().hex
        now = timestamp(self._clock())
        with self._database.connect() as db:
            if conversation_id is None:
                conversation_id = conversations.create(db, text, now)
            elif not conversations.exists(db, conversation_id):
                raise UnknownConversation(UNKNOWN_CONVERSATION)
            wait = conversations.busy(db, conversation_id)
            conversations.add_task(db, conversation_id, task_id, now)
            if wait:
                conversations.enqueue(db, task_id, text, now)
            else:
                self._insert(db, task_id, text)
        if not wait:
            self._launch(task_id, text, conversation_id)
        view = self.get(task_id)
        if view is None:
            raise LookupError(task_id)
        return view

    def start_queued(self) -> None:
        """At start (on the event loop): each Conversation's queue moves again."""
        with self._database.connect() as db:
            waiting = conversations.waiting(db)
        for conversation_id in waiting:
            self._next(conversation_id)

    def _insert(self, db: sqlite3.Connection, task_id: str, text: str) -> None:
        db.execute(
            "INSERT INTO tasks (id, text, status, started_at) VALUES (?, ?, 'working', ?)",
            (task_id, text, timestamp(self._clock())),
        )

    def _launch(self, task_id: str, text: str, conversation_id: str | None) -> None:
        job = asyncio.get_running_loop().create_task(self._run(task_id, text, conversation_id))
        self._running.add(job)
        job.add_done_callback(self._running.discard)

    def _next(self, conversation_id: str) -> None:
        """Starts the Conversation's oldest waiting message, if any."""
        with self._database.connect() as db:
            queued = conversations.take_next(db, conversation_id)
            if queued is not None:
                self._insert(db, queued.id, queued.text)
        if queued is not None:
            self._launch(queued.id, queued.text, conversation_id)
            self._signal(queued.id)

    def get(self, task_id: str) -> TaskView | None:
        with self._database.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is not None:
                return _view(row, conversations.of_task(db, task_id))
            queued = conversations.queued(db, task_id)
        return None if queued is None else _queued_view(queued)

    def recent(self, limit: int = 50) -> list[TaskView]:
        """The latest Tasks, oldest first."""
        with self._database.connect() as db:
            rows = db.execute(
                "SELECT * FROM (SELECT t.rowid AS seq, t.*, c.conversation_id FROM tasks t "
                "LEFT JOIN conversation_tasks c ON c.task_id = t.id "
                "ORDER BY t.started_at DESC, seq DESC LIMIT ?) ORDER BY started_at, seq",
                (limit,),
            ).fetchall()
        return [_view(row, row["conversation_id"]) for row in rows]

    def conversation(self, conversation_id: str, limit: int = 100) -> list[TaskView]:
        """A Conversation's latest Tasks, waiting ones too, in the order they were sent.
        Raises `UnknownConversation`."""
        with self._database.connect() as db:
            if not conversations.exists(db, conversation_id):
                raise UnknownConversation(UNKNOWN_CONVERSATION)
            ids = [
                row["task_id"]
                for row in db.execute(
                    "SELECT task_id FROM conversation_tasks WHERE conversation_id = ? "
                    "ORDER BY rowid DESC LIMIT ?",
                    (conversation_id, limit),
                ).fetchall()
            ]
        views = [self.get(task_id) for task_id in reversed(ids)]
        return [view for view in views if view is not None]

    async def watch(self, task_id: str) -> AsyncIterator[TaskView]:
        """The Task now, then again each time it changes, until it ends."""
        while True:
            changed = self._changed.setdefault(task_id, asyncio.Event())
            view = self.get(task_id)
            if view is None:
                return
            yield view
            if view.status not in {"queued", "working"}:
                return
            await changed.wait()

    async def aclose(self) -> None:
        self._closing = True
        for job in list(self._running):
            job.cancel()
        await asyncio.gather(*self._running, return_exceptions=True)

    def _update(self, task_id: str, sql: str, params: tuple[Any, ...]) -> None:
        with self._database.connect() as db:
            db.execute(f"UPDATE tasks SET {sql} WHERE id = ?", (*params, task_id))  # noqa: S608
        self._signal(task_id)

    def _signal(self, task_id: str) -> None:
        changed = self._changed.pop(task_id, None)
        if changed is not None:
            changed.set()

    def _end(self, task_id: str, *, answer: str | None, failure: str | None, lines: list[str]):
        status = "done" if answer is not None else "failed"
        self._update(
            task_id,
            "status = ?, answer = ?, failure = ?, lines = ?, ended_at = ?",
            (status, answer, failure, json.dumps(lines), timestamp(self._clock())),
        )

    async def _run(self, task_id: str, text: str, conversation_id: str | None) -> None:
        with self._database.connect() as db:
            read_private = conversation_id is not None and conversations.read_private(
                db, conversation_id
            )
        thread_id = conversation_id or task_id
        grant = self._gateway.open(task_id, thread_id, self._model, read_private=read_private)
        answer: str | None = None
        failure: str | None = None
        steps: list[dict[str, str]] = []
        step_count = 0
        try:
            request = TaskRequest(
                task_id=task_id,
                thread_id=thread_id,
                text=text,
                system_prompt=system_prompt(self._clock()),
                model=self._model,
                key=grant.key,
                read_private=read_private,
                context_tokens=context_tokens(self._model),
            )
            async for line in self._runner.run(request):
                event = events.parse_event(line)
                if event is None or answer is not None or failure is not None:
                    continue
                match event:
                    case StepEvent(tool=tool):
                        words = events.step_words(tool, self._gateway.tools.steps())
                        steps = [*steps, {"at": timestamp(self._clock()), "text": words}]
                        steps = steps[-events.STEPS_KEPT :]
                        step_count += 1
                        self._update(
                            task_id, "steps = ?, step_count = ?", (json.dumps(steps), step_count)
                        )
                    case PlanEvent(items=items):
                        plan = events.plan_items([(i.text, i.status) for i in items])
                        self._update(task_id, "plan = ?", (json.dumps(plan),))
                    case AnswerEvent(text=answer_text):
                        answer = events.answer_text(answer_text) or None
                        if answer is None:
                            failure = NO_ANSWER
                    case FailedEvent(reason=reason):
                        failure = events.one_line(reason, events.REASON_LIMIT) or NO_ANSWER
        except AgentUnavailable as unavailable:
            failure = str(unavailable)
        except asyncio.CancelledError:
            failure = RESTARTED
            raise
        except Exception:
            log.exception("Task %s: the agent's run failed", task_id)
            failure = NO_ANSWER
        finally:
            self._gateway.close(grant)
            if answer is None and failure is None:
                failure = NO_ANSWER
            self._end(task_id, answer=answer, failure=failure, lines=list(grant.answer_lines))
            if conversation_id is not None:
                if grant.read_private:
                    with self._database.connect() as db:
                        conversations.mark_read_private(db, conversation_id)
                if not self._closing:
                    self._next(conversation_id)
