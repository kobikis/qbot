"""Tasks: one request to qbot and its answer. The app starts the agent for it, reads its progress
as it comes, keeps it in the database, and tells whoever watches (the Chat page, over SSE).

**When the agent is down** (qbot#6, decision Q25b):
- If the agent can't start (`AgentUnavailable`: Docker isn't running, the image is missing…), the
  Task waits in the queue ("queued", with the `WAITING` words) and so does every Task asked after
  it. The app asks the runner (`PreparedRunner.prepare`) every `retry_every` seconds until it can
  start, then runs the queue in the order the Tasks were asked.
- If the agent stops under a Task (its lines end with no answer and no failure: a killed or
  crashed container), the app restarts it and the Task resumes once from its last checkpoint
  (`TaskRequest.resume`); new Tasks queue meanwhile. If it stops again, the Task fails with
  `STOPPED_TWICE`.
- A Task left working when the app itself stopped resumes when it starts, and that counts as a
  stop. Shutting the app down cleanly puts its running Tasks back in the queue instead.
- Schedule runs and Watches that ask qbot start Tasks here, so they queue the same way.

**Waiting for the Owner** (qbot#8): a run that pauses before a tool marked for approval
(`qbot.inbox`) leaves its Task "waiting": its Proposals are in the Inbox and no run is under way.
A Question among them (`qbot.questions`) is in its view, and waits for the Owner's answer.
`after_decision` starts (or queues) the next run once they are all decided, with the decisions
(`TaskRequest.decisions`). A waiting Task survives a restart: its thread is checkpointed in the
app's database, and `recover_unfinished` leaves it alone.

**Conversations** (qbot#7): every Task belongs to one (`qbot.conversations`), whose id is the
agent's thread, so a follow-up sees the earlier turns. A message sent while a Task of its
Conversation is working (or waiting for the agent) waits in `queued_tasks` ("queued", with the
`QUEUED` words) and becomes a Task, with the same id, once that Task has ended: so a Conversation
has at most one Task at work, and its messages run in the order they were sent. A Conversation
also remembers whether any of its Tasks read something private (ADR-0004); its next Task starts
so.

**Its model** (qbot#37): each Task records where it came from (the Owner, a Schedule, a Watch)
and the Claude model the Owner named for it (a `haiku:`/`sonnet:`/`opus:` prefix, taken off the
text the agent sees, or the Chat page's picker) when it is asked (`qbot.tasks.origins`); its model
is chosen from them when its first run starts (`qbot.model.task`). On Claude, each run's budget
is the smaller of the Task's own and what is left of the month's limit (`qbot.model.monthly`).
"""

import asyncio
import json
import logging
import sqlite3
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from qbot.agent.protocol import (
    AnswerEvent,
    Decision,
    FailedEvent,
    MessageFile,
    PausedEvent,
    PlanEvent,
    StepEvent,
    TaskRequest,
)
from qbot.charts.store import Chart
from qbot.charts.store import from_json as charts_from_json
from qbot.conversations import store as conversations
from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.usage import Usage
from qbot.inbox import store as inbox
from qbot.inbox.store import ProposalView
from qbot.model import monthly
from qbot.model import settings as model_settings
from qbot.model.catalog import dollars
from qbot.model.routing import Origin, model_prefix
from qbot.model.task import (
    ChosenModel,
    ModelUnavailable,
    TaskModel,
    dump_task_model,
    load_task_model,
)
from qbot.tasks import events, file_names, origins
from qbot.tasks.context import context_tokens
from qbot.tasks.ended import task_ended
from qbot.tasks.prompt import area_prompt_parts, system_prompt
from qbot.tasks.runner import AgentRunner, AgentUnavailable, PreparedRunner
from qbot.time_zone import owner_zone

log = logging.getLogger("qbot.tasks")

NO_ANSWER = "qbot's agent stopped without an answer. Ask again."
WAITING = "qbot's agent is restarting; I'll answer as soon as it's back."
STOPPED_TWICE = "Couldn't finish: qbot's agent stopped twice. Ask again."
QUEUED = "Queued: I'll take this once I've answered the last one."
UNKNOWN_CONVERSATION = "That conversation isn't there any more: start a new chat."
# How often the app asks whether the agent can start again, while it can't.
RETRY_EVERY = 5.0

Status = Literal["queued", "working", "waiting", "done", "failed"]
AgentState = Literal["up", "restarting", "down"]


class UnknownConversation(LookupError):
    """The message names a Conversation qbot doesn't have."""


class TaskModels(Protocol):
    async def for_task(
        self, text: str, *, origin: Origin = "owner", named: str | None = None
    ) -> ChosenModel:
        """The model a Task for `text` runs on; `ModelUnavailable` (in words) if it can't run."""
        ...


def budget_stop(budget_usd: float, spent_usd: float) -> str:
    """The line a Task over its budget ends with."""
    return (
        f"qbot stopped this Task at its {dollars(budget_usd)} budget, after spending about "
        f"${spent_usd:.2f}. Raise the Task budget in Settings → Model, or ask for less at once."
    )


class Step(BaseModel):
    at: str
    text: str


class PlanStep(BaseModel):
    text: str
    status: Literal["pending", "in_progress", "completed"]


class TaskCost(BaseModel):
    """What the gateway counted for the Task's model calls: tokens, and on Claude the estimated
    cost in dollars (0 on Ollama, which runs on this Mac)."""

    usd: float
    inputTokens: int
    outputTokens: int
    cacheWriteTokens: int
    cacheReadTokens: int


class TaskView(BaseModel):
    id: str
    conversationId: str | None
    text: str
    status: Status
    notice: str | None
    startedAt: str
    endedAt: str | None
    answer: str | None
    failure: str | None
    steps: list[Step]
    stepCount: int
    plan: list[PlanStep]
    lines: list[str]
    # What it ran on ("Sonnet 5.6", "qwen3:8b on Ollama"), and what it cost, once it ended.
    model: str | None
    cost: TaskCost | None
    # qbot wrote the answer itself, with no model (a Watch's notice): plain text, not Markdown.
    plain: bool = False
    # What the model asked qbot to draw under the answer (`qbot.charts`, qbot#84).
    charts: list[Chart] = Field(default_factory=list[Chart])
    # While it is "waiting" on a Question (`qbot.questions`, qbot#116): what it asks the Owner.
    question: ProposalView | None = None


class AgentStatus(BaseModel):
    """Whether the agent can run Tasks now: the UI's banner. `problem` says why it can't, in the
    Owner's words, while it is down; `waiting` is how many Tasks wait for it."""

    state: AgentState
    problem: str | None
    waiting: int


_VIEW_SQL = (
    "SELECT t.rowid AS seq, t.*, COALESCE(r.waiting, 0) AS waiting, c.conversation_id "
    "FROM tasks t LEFT JOIN task_agent_runs r ON r.task_id = t.id "
    "LEFT JOIN conversation_tasks c ON c.task_id = t.id"
)


def _view(db: sqlite3.Connection, row: Any) -> TaskView:
    paused = row["status"] == "working" and row["paused_at"] is not None
    queued = row["status"] == "working" and not paused and bool(row["waiting"])
    return TaskView(
        id=row["id"],
        conversationId=row["conversation_id"],
        text=row["text"],
        status="waiting" if paused else "queued" if queued else row["status"],
        notice=WAITING if queued else None,
        startedAt=row["started_at"],
        endedAt=row["ended_at"],
        answer=row["answer"],
        failure=row["failure"],
        steps=json.loads(row["steps"]),
        stepCount=row["step_count"],
        plan=json.loads(row["plan"]),
        lines=json.loads(row["lines"]),
        model=row["model"],
        cost=None if row["cost"] is None else TaskCost.model_validate_json(row["cost"]),
        plain=bool(row["plain_answer"]),
        charts=charts_from_json(row["charts"]),
        question=inbox.waiting_question(db, row["id"]) if paused else None,
    )


def _queued_view(queued: conversations.Queued) -> TaskView:
    """A message waiting for its Conversation's Task: a Task not started, sent at `startedAt`."""
    return TaskView(
        id=queued.id,
        conversationId=queued.conversation_id,
        text=queued.text,
        status="queued",
        notice=QUEUED,
        startedAt=queued.queued_at,
        endedAt=None,
        answer=None,
        failure=None,
        steps=[],
        stepCount=0,
        plan=[],
        lines=[],
        model=None,
        cost=None,
    )


def _usage(cost: TaskCost) -> Usage:
    return Usage(
        input_tokens=cost.inputTokens,
        output_tokens=cost.outputTokens,
        cache_write_tokens=cost.cacheWriteTokens,
        cache_read_tokens=cost.cacheReadTokens,
        usd=cost.usd,
    )


def _cost(grant: Grant) -> str | None:
    usage = grant.usage
    if usage.tokens == 0:
        return None
    return TaskCost(
        usd=round(usage.usd, 6),
        inputTokens=usage.input_tokens,
        outputTokens=usage.output_tokens,
        cacheWriteTokens=usage.cache_write_tokens,
        cacheReadTokens=usage.cache_read_tokens,
    ).model_dump_json()


class TaskService:
    def __init__(
        self,
        *,
        database: Database,
        clock: Clock,
        gateway: Gateway,
        runner: AgentRunner,
        models: TaskModels,
    ) -> None:
        self._database = database
        self._clock = clock
        self._gateway = gateway
        self._runner = runner
        self._models = models
        self._changed: dict[str, asyncio.Event] = {}
        self._running: set[asyncio.Task[None]] = set()
        self._calls: dict[str, Counter[str]] = {}
        # Each Task's message files, in memory only, until it ends (qbot.tasks.files).
        self._files: dict[str, list[MessageFile]] = {}
        self._state: AgentState = "up"
        self._problem: str | None = None
        self._recovery: asyncio.Task[None] | None = None
        # Asked for again while a recovery runs (its wait_first): it goes round once more.
        self._recover_again: bool | None = None
        self.retry_every = RETRY_EVERY
        self._closing = False

    def recover_unfinished(self) -> None:
        """At start (`begin` calls it, in a worker thread), for the Tasks the last run of the app
        left working: one that was running counts a stop of the agent and waits to resume (or
        fails, if it had stopped before); one that was queued stays queued."""
        with self._database.connect() as db:
            rows = db.execute(
                "SELECT t.id, COALESCE(r.stops, 0) AS stops, COALESCE(r.waiting, 0) AS waiting "
                "FROM tasks t LEFT JOIN task_agent_runs r ON r.task_id = t.id "
                "WHERE t.status = 'working' AND t.paused_at IS NULL"
            ).fetchall()
            for row in rows:
                if row["waiting"]:
                    continue
                if row["stops"] >= 1:
                    db.execute(
                        "UPDATE tasks SET status = 'failed', failure = ?, ended_at = ? "
                        "WHERE id = ?",
                        (STOPPED_TWICE, timestamp(self._clock()), row["id"]),
                    )
                    continue
                db.execute(
                    "INSERT INTO task_agent_runs (task_id, runs, stops, waiting) "
                    "VALUES (?, 1, 1, 1) ON CONFLICT (task_id) "
                    "DO UPDATE SET runs = MAX(runs, 1), stops = stops + 1, waiting = 1",
                    (row["id"],),
                )
            waiting = db.execute("SELECT 1 FROM task_agent_runs WHERE waiting = 1").fetchone()
        if waiting is not None:
            self._state = "restarting"

    async def begin(self) -> None:
        """As the app starts serving: takes up the Tasks the last run left (`recover_unfinished`),
        checks the agent can start, so the banner says so if it can't, and runs those that wait."""
        await asyncio.to_thread(self.recover_unfinished)
        self._recover(wait_first=False)
        with self._database.read() as db:
            waiting = conversations.waiting(db)
        for conversation_id in waiting:
            await self._next(conversation_id)

    async def start(
        self,
        text: str,
        files: list[MessageFile] | None = None,
        *,
        conversation_id: str | None = None,
        then: Callable[[sqlite3.Connection, str], None] | None = None,
        origin: Origin = "owner",
        model: str | None = None,
    ) -> TaskView:
        """A Task for `text`, in Conversation `conversation_id`, or in a new one. Returns it
        working, or queued: behind its Conversation's Task at work, or while the agent is down.
        Raises `UnknownConversation`. `files`, the message's Attachments, go to this Task's agent
        only and are kept in memory only, never stored: a Task resumed after qbot restarts has
        lost them (its Conversation still names them), and so has a message that was still
        queued. `then(db, task_id)` writes what goes with the Task (the Schedule it is a run of,
        say) in the same transaction, so it is there before the Task's run begins.

        `origin` is where it came from: a Schedule's or a Watch's Task runs on the routine model,
        or on `model`, the one the Owner picked for that Schedule.
        The Owner's runs on the Claude model their message names (`opus: …`, taken off its text),
        else on `model` (the Chat page's picker), else on the one the routing question picks."""
        named = model
        if origin == "owner":
            prefixed, text = model_prefix(text)
            named = prefixed or named
        task_id = uuid.uuid4().hex
        now = timestamp(self._clock())
        async with self._database.transaction() as db:
            if conversation_id is None:
                conversation_id = conversations.create(db, text, now)
            elif not conversations.exists(db, conversation_id):
                raise UnknownConversation(UNKNOWN_CONVERSATION)
            behind = conversations.busy(db, conversation_id)
            conversations.add_task(db, conversation_id, task_id, now)
            file_names.record(db, task_id, [f.name for f in files or ()])
            origins.record(db, task_id, origin, named)
            if behind:
                conversations.enqueue(db, task_id, text, now)
                launch = False
            else:
                launch = self._admit(db, task_id, text)
            if then is not None:
                then(db, task_id)
        if files:
            self._files[task_id] = files
        if launch:
            self._launch(task_id)
        view = self.get(task_id)
        if view is None:
            raise LookupError(task_id)
        return view

    async def tell(
        self,
        text: str,
        answer: str,
        *,
        then: Callable[[sqlite3.Connection, str], None] | None = None,
    ) -> TaskView:
        """A Task qbot answers itself, with no model (a Watch's notice): done at once, in a
        Conversation of its own, its answer plain text. The agent plays no part, so it works
        while the agent is down. `then(db, task_id)` writes what goes with it, as for `start`;
        the end-of-Task hooks run in the same transaction, as for any Task."""
        task_id = uuid.uuid4().hex
        now = timestamp(self._clock())
        async with self._database.transaction() as db:
            conversation_id = conversations.create(db, text, now)
            conversations.add_task(db, conversation_id, task_id, now)
            db.execute(
                "INSERT INTO tasks (id, text, status, started_at, ended_at, answer, "
                "plain_answer) VALUES (?, ?, 'done', ?, ?, ?, 1)",
                (task_id, text, now, now, answer),
            )
            if then is not None:
                then(db, task_id)
            task_ended(db, self._clock(), task_id, "done")
        self._notify(task_id)
        view = self.get(task_id)
        if view is None:
            raise LookupError(task_id)
        return view

    def _admit(self, db: sqlite3.Connection, task_id: str, text: str) -> bool:
        """The Task starts now (True), or waits while the agent is down."""
        waits = self._state != "up"
        db.execute(
            "INSERT INTO tasks (id, text, status, started_at) VALUES (?, ?, 'working', ?)",
            (task_id, text, timestamp(self._clock())),
        )
        db.execute(
            "INSERT INTO task_agent_runs (task_id, waiting) VALUES (?, ?)", (task_id, int(waits))
        )
        return not waits

    async def _next(self, conversation_id: str) -> None:
        """The Conversation's oldest waiting message becomes its Task, if there is one."""
        async with self._database.transaction() as db:
            queued = conversations.take_next(db, conversation_id)
            launch = queued is not None and self._admit(db, queued.id, queued.text)
        if queued is None:
            return
        if launch:
            self._launch(queued.id)
        self._notify(queued.id)

    async def after_decision(self, task_id: str) -> bool:
        """Continues a waiting Task once none of its Proposals waits (after the decision is
        committed): runs it, or queues it while the agent is down. False if it isn't ready, or
        not waiting."""
        waits = self._state != "up"
        async with self._database.transaction() as db:
            if inbox.decisions(db, task_id) is None:
                return False
            changed = db.execute(
                "UPDATE tasks SET paused_at = NULL WHERE id = ? AND status = 'working' "
                "AND paused_at IS NOT NULL",
                (task_id,),
            ).rowcount
            if changed:
                db.execute(
                    "UPDATE task_agent_runs SET waiting = ? WHERE task_id = ?",
                    (int(waits), task_id),
                )
        if not changed:
            return False
        if not waits:
            self._launch(task_id)
        self._notify(task_id)
        return True

    async def end_waiting(self, task_id: str, failure: str) -> bool:
        """Ends a Task that waits for the Owner's decisions, as failed with `failure`: what it
        proposed is rejected, so nothing of it runs, and it never resumes. For a Schedule's run
        that a later run replaces (qbot#44). False, changing nothing, unless it still waits: one
        the Owner decided meanwhile goes on."""
        now = timestamp(self._clock())
        async with self._database.transaction() as db:
            row = db.execute(
                "SELECT lines FROM tasks WHERE id = ? AND status = 'working' "
                "AND paused_at IS NOT NULL",
                (task_id,),
            ).fetchone()
            if row is None:
                return False
            rejected = db.execute(
                "UPDATE proposals SET status = 'rejected', decided_at = ?, decided_by = 'app' "
                "WHERE task_id = ? AND status = 'waiting'",
                (now, task_id),
            ).rowcount
            if rejected == 0:
                return False  # Every decision is made: it resumes.
            # No decision resumes it now (`after_decision` needs it paused).
            db.execute("UPDATE tasks SET paused_at = NULL WHERE id = ?", (task_id,))
        await self._end(task_id, answer=None, failure=failure, lines=json.loads(row["lines"]))
        return True

    def get(self, task_id: str) -> TaskView | None:
        with self._database.read() as db:
            row = db.execute(f"{_VIEW_SQL} WHERE t.id = ?", (task_id,)).fetchone()
            if row is not None:
                return _view(db, row)
            queued = conversations.queued(db, task_id)
        return None if queued is None else _queued_view(queued)

    def conversation(self, conversation_id: str, limit: int = 100) -> list[TaskView]:
        """A Conversation's latest Tasks, waiting ones too, in the order they were sent.
        Raises `UnknownConversation`."""
        with self._database.read() as db:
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

    def recent(self, limit: int = 50) -> list[TaskView]:
        """The latest Tasks, oldest first, as the chat shows them."""
        with self._database.read() as db:
            rows = db.execute(
                f"SELECT * FROM ({_VIEW_SQL} ORDER BY t.started_at DESC, seq DESC LIMIT ?) "  # noqa: S608
                "ORDER BY started_at, seq",
                (limit,),
            ).fetchall()
            return [_view(db, row) for row in rows]

    def agent_status(self) -> AgentStatus:
        with self._database.read() as db:
            waiting = db.execute(
                "SELECT COUNT(*) FROM task_agent_runs r JOIN tasks t ON t.id = r.task_id "
                "WHERE r.waiting = 1 AND t.status = 'working'"
            ).fetchone()[0]
        return AgentStatus(state=self._state, problem=self._problem, waiting=waiting)

    async def watch(
        self, task_id: str, *, through_waiting: bool = False
    ) -> AsyncIterator[TaskView]:
        """The Task now, then again each time it changes, until it ends, or (unless
        `through_waiting`, as Slack and Telegram follow it) until it waits for the Owner."""
        following = ("queued", "working", "waiting") if through_waiting else ("queued", "working")
        while True:
            changed = self._changed.setdefault(task_id, asyncio.Event())
            view = self.get(task_id)
            if view is None:
                return
            yield view
            if view.status not in following:
                return
            await changed.wait()

    async def aclose(self) -> None:
        self._closing = True
        jobs = [*self._running, *([self._recovery] if self._recovery is not None else [])]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    def _notify(self, task_id: str) -> None:
        changed = self._changed.pop(task_id, None)
        if changed is not None:
            changed.set()

    async def _update(self, task_id: str, sql: str, params: tuple[Any, ...]) -> None:
        async with self._database.transaction() as db:
            db.execute(f"UPDATE tasks SET {sql} WHERE id = ?", (*params, task_id))  # noqa: S608
        self._notify(task_id)

    async def _end(
        self, task_id: str, *, answer: str | None, failure: str | None, lines: list[str]
    ) -> None:
        """The Task ends, and its Conversation's next message, if any, starts."""
        status = "done" if answer is not None else "failed"
        self._calls.pop(task_id, None)
        self._files.pop(task_id, None)
        async with self._database.transaction() as db:
            db.execute(
                "UPDATE tasks SET status = ?, answer = ?, failure = ?, lines = ?, ended_at = ? "
                "WHERE id = ?",
                (status, answer, failure, json.dumps(lines), timestamp(self._clock()), task_id),
            )
            # With the end, so whoever sees it end sees what the areas did then too.
            task_ended(db, self._clock(), task_id, status)
        self._notify(task_id)
        with self._database.read() as db:
            conversation_id = conversations.of_task(db, task_id)
        if conversation_id is not None and not self._closing:
            await self._next(conversation_id)

    async def _requeue(self, task_id: str, *, ran: bool, stopped: bool, lines: list[str]) -> None:
        """Back in the queue: the agent couldn't start (`ran` False), stopped under it, or the
        app is shutting down."""
        async with self._database.transaction() as db:
            db.execute("UPDATE tasks SET lines = ? WHERE id = ?", (json.dumps(lines), task_id))
            db.execute(
                "UPDATE task_agent_runs SET waiting = 1, runs = runs + ?, stops = stops + ? "
                "WHERE task_id = ?",
                (int(ran), int(stopped), task_id),
            )
        self._notify(task_id)

    async def _pause(
        self, task_id: str, thread_id: str, paused: PausedEvent, lines: list[str]
    ) -> bool:
        """Puts the run's paused calls in the Inbox. True if any waits for the Owner (the Task
        waits), False if the app refused them all (the thread goes on at once)."""
        async with self._database.transaction() as db:
            waiting = inbox.open_pause(
                db,
                task_id=task_id,
                thread_id=thread_id,
                paused=paused,
                tools=self._gateway.tools,
                clock=self._clock,
                state=self._gateway.state,
            )
            db.execute(
                "UPDATE tasks SET paused_at = ?, lines = ? WHERE id = ?",
                (timestamp(self._clock()) if waiting else None, json.dumps(lines), task_id),
            )
        self._notify(task_id)
        return waiting > 0

    def _launch(self, task_id: str) -> asyncio.Event:
        """Runs the Task; the event is set once its request is handed to the agent (or the run
        ended before that)."""
        handed = asyncio.Event()
        job = asyncio.get_running_loop().create_task(self._run(task_id, handed))
        self._running.add(job)
        job.add_done_callback(self._running.discard)
        job.add_done_callback(lambda _: handed.set())
        return handed

    # The agent's health: up, restarting after it stopped, or down saying why.

    def _agent_stopped(self) -> None:
        if self._state == "up":
            self._state = "restarting"
        self._recover(wait_first=False)

    def _agent_unavailable(self, problem: str) -> None:
        self._state, self._problem = "down", problem
        self._recover(wait_first=True)

    def _recover(self, *, wait_first: bool) -> None:
        if self._recovery is not None and not self._recovery.done():
            # The agent went again while the queue drained: once through, it starts over.
            self._recover_again = wait_first and self._recover_again is not False
            return
        self._recover_again = None
        self._recovery = asyncio.get_running_loop().create_task(
            self._recover_then_drain(wait_first)
        )

    async def _recover_then_drain(self, wait_first: bool) -> None:
        while True:
            await self._recover_once(wait_first)
            if self._recover_again is None:
                return
            wait_first, self._recover_again = self._recover_again, None

    async def _recover_once(self, wait_first: bool) -> None:
        if wait_first:
            await asyncio.sleep(self.retry_every)
        while True:
            try:
                if isinstance(self._runner, PreparedRunner):
                    await self._runner.prepare()
                break
            except AgentUnavailable as unavailable:
                self._state, self._problem = "down", str(unavailable)
            except Exception as error:
                log.exception("Couldn't check qbot's agent can start")
                self._state = "down"
                self._problem = f"qbot's agent can't start ({type(error).__name__})."
            await asyncio.sleep(self.retry_every)
        self._state, self._problem = "up", None
        await self._drain()

    async def _drain(self) -> None:
        """Runs every waiting Task, in the order they were asked. Each stops waiting as it is
        launched, so one qbot stops before reaching still waits (and isn't charged a stop)."""
        with self._database.read() as db:
            rows = db.execute(
                "SELECT t.id FROM tasks t JOIN task_agent_runs r ON r.task_id = t.id "
                "WHERE r.waiting = 1 AND t.status = 'working' ORDER BY t.started_at, t.rowid"
            ).fetchall()
        for row in rows:
            async with self._database.transaction() as db:
                taken = db.execute(
                    "UPDATE task_agent_runs SET waiting = 0 WHERE task_id = ? AND waiting = 1",
                    (row["id"],),
                ).rowcount
            if not taken:
                continue  # Launched meanwhile.
            handed = self._launch(row["id"])
            self._notify(row["id"])
            # In order: the next one starts once this one's request has reached the agent.
            await handed.wait()

    async def _task_model(self, task_id: str, row: Any) -> ChosenModel | None:
        """What the Task runs on: the model Settings → Model names when its first run starts (so
        a change takes effect on the next Task), and the same one on every later run (a resume,
        or a run after the Owner's decisions). None if it can't run: the Task has ended."""
        if row["run_on"] is not None:
            return ChosenModel(load_task_model(row["run_on"]))
        with self._database.read() as db:
            origin = origins.of_task(db, task_id)
        try:
            chosen = await self._models.for_task(
                row["text"], origin=origin.origin, named=origin.named
            )
        except ModelUnavailable as unavailable:
            await self._end(
                task_id, answer=None, failure=str(unavailable), lines=json.loads(row["lines"])
            )
            return None
        model = chosen.model
        await self._update(task_id, "model = ?, run_on = ?", (model.label, dump_task_model(model)))
        return chosen

    def _budget(self, task_id: str, model: TaskModel) -> monthly.Budget | None:
        """A run's budget on Claude: the Task's own, or what is left of the month's limit."""
        if model.choice.provider != "anthropic" or model.budget_usd is None:
            return None
        with self._database.read() as db:
            return monthly.task_budget(
                db,
                self._clock(),
                owner_zone(),
                task_id=task_id,
                task_budget_usd=model.budget_usd,
                limit_usd=model_settings.load(db).monthly_limit_usd,
            )

    async def _run(self, task_id: str, handed: asyncio.Event) -> None:
        """One run of the agent for the Task: to its end, or back into the queue."""
        with self._database.read() as db:
            row = db.execute(
                "SELECT t.text, t.steps, t.step_count, t.lines, t.run_on, t.cost, r.runs, r.stops "
                "FROM tasks t JOIN task_agent_runs r ON r.task_id = t.id WHERE t.id = ?",
                (task_id,),
            ).fetchone()
            conversation_id = conversations.of_task(db, task_id)
            read_private = conversation_id is not None and conversations.read_private(
                db, conversation_id
            )
            # The Owner's decisions on the latest pause, once all are made (else None).
            decisions: dict[str, list[Decision]] | None = inbox.decisions(db, task_id)
        chosen = await self._task_model(task_id, row)
        if chosen is None:
            return
        model = chosen.model
        budget = self._budget(task_id, model)
        # A Task from before Conversations is a thread of its own.
        thread_id = conversation_id or task_id
        grant = self._gateway.open(
            task_id,
            thread_id,
            model.choice,
            subagent_model=model.subagent_model,
            budget_usd=None if budget is None else budget.usd,
            monthly_limit_usd=None if budget is None else budget.monthly_limit_usd,
            ollama_base=model.ollama_base,
            read_private=read_private,
        )
        # Its budget holds across its runs: a resumed run starts from what the last ones spent.
        if row["cost"] is not None:
            grant.usage.add(_usage(TaskCost.model_validate_json(row["cost"])))
        # The routing question, asked before its first run, is part of its cost.
        if chosen.question is not None:
            grant.usage.add(chosen.question)
        # A resumed run goes on with what the last one did: its tool-call counts, its lines.
        grant.calls.update(self._calls.get(task_id, Counter[str]()))
        for line in json.loads(row["lines"]):
            grant.add_answer_line(line)
        answer: str | None = None
        failure: str | None = None
        unavailable: str | None = None
        paused: PausedEvent | None = None
        steps: list[dict[str, str]] = json.loads(row["steps"])
        step_count: int = row["step_count"]
        try:
            request = TaskRequest(
                task_id=task_id,
                thread_id=thread_id,
                text=row["text"],
                system_prompt=system_prompt(
                    self._clock(), area_prompt_parts(self._database, task_id)
                ),
                model=model.choice,
                subagent_model=model.subagent_model,
                key=grant.key,
                resume=row["runs"] > 0,
                read_private=read_private,
                context_tokens=context_tokens(model.choice),
                decisions=decisions,
                files=self._files.get(task_id, []),
            )
            handed.set()
            async for line in self._runner.run(request):
                event = events.parse_event(line)
                if event is None or answer is not None or failure is not None or paused:
                    continue
                match event:
                    case StepEvent(tool=tool):
                        words = events.step_words(tool, self._gateway.tools.steps())
                        steps = [*steps, {"at": timestamp(self._clock()), "text": words}]
                        steps = steps[-events.STEPS_KEPT :]
                        step_count += 1
                        await self._update(
                            task_id, "steps = ?, step_count = ?", (json.dumps(steps), step_count)
                        )
                    case PlanEvent(items=items):
                        plan = events.plan_items([(i.text, i.status) for i in items])
                        await self._update(task_id, "plan = ?", (json.dumps(plan),))
                    case AnswerEvent(text=answer_text):
                        answer = events.answer_text(answer_text) or None
                        if answer is None:
                            failure = NO_ANSWER
                    case FailedEvent(reason=reason):
                        failure = events.one_line(reason, events.REASON_LIMIT) or NO_ANSWER
                    case PausedEvent():
                        paused = event
        except AgentUnavailable as error:
            unavailable = str(error)
        except asyncio.CancelledError:
            # The app is shutting down: the Task waits for its next start, its stop not counted.
            self._gateway.close(grant)
            await self._keep_private_read(conversation_id, grant.read_private)
            await self._update(task_id, "cost = ?", (_cost(grant),))
            await self._requeue(task_id, ran=True, stopped=False, lines=list(grant.answer_lines))
            raise
        except Exception:
            log.exception("Task %s: the agent's run failed", task_id)
        self._gateway.close(grant)
        await self._keep_private_read(conversation_id, grant.read_private)
        self._calls[task_id] = grant.calls
        await self._update(task_id, "cost = ?", (_cost(grant),))
        lines = list(grant.answer_lines)
        if answer is None and grant.budget_stopped and grant.monthly_limit_usd is not None:
            failure = monthly.limit_stop(
                grant.monthly_limit_usd, grant.usage.usd, self._clock(), owner_zone()
            )
            paused = None
        elif answer is None and grant.budget_stopped and grant.budget_usd is not None:
            failure = budget_stop(grant.budget_usd, grant.usage.usd)
            paused = None
        if paused is not None:
            try:
                if not await self._pause(task_id, thread_id, paused, lines):
                    self._launch(task_id)  # Nothing for the Owner: go on with the refusals.
                return
            except inbox.MalformedPause as malformed:
                failure = str(malformed)
        if answer is not None or failure is not None:
            await self._end(task_id, answer=answer, failure=failure, lines=lines)
        elif unavailable is not None:
            await self._requeue(task_id, ran=False, stopped=False, lines=lines)
            self._agent_unavailable(unavailable)
        elif row["stops"] >= 1:
            await self._end(task_id, answer=None, failure=STOPPED_TWICE, lines=lines)
        else:
            log.warning("Task %s: qbot's agent stopped under it; it resumes once", task_id)
            await self._requeue(task_id, ran=True, stopped=True, lines=lines)
            self._agent_stopped()

    async def _keep_private_read(self, conversation_id: str | None, read_private: bool) -> None:
        """A Task that read something private marks its Conversation, for the Tasks after it."""
        if conversation_id is not None and read_private:
            async with self._database.transaction() as db:
                conversations.mark_read_private(db, conversation_id)
