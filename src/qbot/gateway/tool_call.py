"""One call of a gateway tool, from a running Task's agent: everything the gateway enforces about it
(ADR-0001, 0003, 0004). `ToolCalls.call` runs it and gives its result, or raises `CallRefused` with
a kind and the words for the model. It knows nothing of HTTP: `/tools/call` (`qbot.gateway`) parses
the request and turns a kind into a status.

In this order:
1. the tool exists, the Task has calls of it left, and the arguments fit its strict input;
2. in one write: the approval of an approved call is taken, a call that private-read closing or a
   missing approval refuses is refused, and the call is counted;
3. the tool runs, with the Owner's text where they edited it;
4. a private read is recorded before its result goes back.

**A call that fails** isn't counted if its tool needs an approval, and gives the approval back, so
the same call may run again. A tool that raises anything but `ToolRefused` failed inside qbot: the
model is told, and so is the Owner, under the answer.

**Transactions** (`qbot.db`): a sync tool's whole call is one write transaction in a worker thread,
so a failure rolls all of it back, its approval too. An async tool never holds the write lock while
it awaits: 2 and 4 are short writes of their own, and its approval is given back by a third.

**A call cancelled midway** (qbot shutting down) isn't a failure: whether an async tool acted isn't
known, so its approval stays used and the Task that resumes can't run it a second time. The Owner is
asked again if the agent still wants it. (A Question's answer may be taken again: `qbot.inbox`.)"""

import asyncio
import inspect
import json
import logging
import sqlite3
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from starlette.datastructures import State

from qbot.db import Database
from qbot.deps import Clock, timestamp
from qbot.gateway import private_reads
from qbot.gateway.grants import Grant
from qbot.gateway.tools import (
    CallRefused,
    GatewayTool,
    ToolContext,
    ToolRegistry,
    ToolResult,
    validation_words,
)
from qbot.inbox import store as inbox

log = logging.getLogger("qbot.gateway")

NOT_APPROVED = (
    "{tool} only runs once the Owner approves it in the Inbox, and only as approved. "
    "Call it as proposed and wait for the Owner's decision."
)
# A tool that failed inside qbot: nothing it did was saved (its transaction rolled back).
TOOL_FAILED = (
    "{tool} failed inside qbot, so nothing it did was saved. Don't call it again in this Task; "
    "say in your answer that it failed."
)
TOOL_FAILED_LINE = "{tool} failed inside qbot: nothing it did was saved"


@dataclass(frozen=True)
class CallResult:
    result: ToolResult
    """What the tool answered, its text cut to the tool's `max_result_chars`."""
    private_read: bool
    """The call read something private of the Owner's."""
    closed: list[str]
    """The tools closed to the Task from now on."""


class ToolCalls:
    def __init__(
        self, *, tools: ToolRegistry, database: Database, clock: Clock, state: State
    ) -> None:
        self._tools = tools
        self._database = database
        self._clock = clock
        self._state = state

    async def call(
        self, grant: Grant, name: str, arguments: dict[str, Any], call_id: str | None
    ) -> CallResult:
        """Raises `CallRefused`; see the module's docstring."""
        tool = self._tools.get(name)
        if tool is None:
            raise CallRefused("unknown", f"qbot has no tool named {name[:64]}.")
        if grant.calls[tool.name] >= tool.max_calls_per_task:
            raise CallRefused(
                "over-cap",
                f"{tool.name} has been called its {tool.max_calls_per_task} times for this "
                "Task. Answer with what you have.",
            )
        made = _Call(
            tool=tool,
            grant=grant,
            arguments=_checked(tool, json.dumps(arguments)),
            call_id=call_id,
            database=self._database,
            clock=self._clock,
            state=self._state,
        )
        try:
            if inspect.iscoroutinefunction(tool.run):
                result, read = await made.run_async()
            else:
                result, read = await asyncio.to_thread(made.run_sync)
        except CallRefused:
            raise
        except Exception:
            # Never silent: the Owner sees it under the answer, the model is told, the log says
            # why. Its transaction has rolled back.
            log.exception("Task %s: gateway tool %s failed", grant.task_id, tool.name)
            _say_once(grant, TOOL_FAILED_LINE.format(tool=tool.name))
            raise CallRefused("failed", TOOL_FAILED.format(tool=tool.name)) from None
        return CallResult(
            result=ToolResult(
                text=_cut(result.text, tool.max_result_chars),
                images=result.images,
                found_nothing=result.found_nothing,
            ),
            private_read=_read_private(tool, result),
            closed=private_reads.closed(self._tools.all(), read),
        )


@dataclass(frozen=True)
class _Call:
    """A call of a tool the Task may still call, with arguments that fit it."""

    tool: GatewayTool[Any]
    grant: Grant
    arguments: Any
    call_id: str | None
    database: Database
    clock: Clock
    state: State

    def run_sync(self) -> tuple[ToolResult, set[str]]:
        """The tool's result, and who holds what the Task has read."""
        with self.database.connect() as db:
            approval, run_with = self._admit(db)
            try:
                result = self.tool.run(self._context(db, approval), run_with)
                if isinstance(result, Awaitable):
                    raise TypeError(f"Gateway tool {self.tool.name} awaits: make it `async def`.")
                return result, self._record(db, result)
            except Exception:
                self._uncount()  # Its approval is given back as the write rolls back.
                raise

    async def run_async(self) -> tuple[ToolResult, set[str]]:
        # Never holding the write lock across the tool's awaits (`qbot.gateway.tools`).
        async with self.database.transaction() as db:
            approval, run_with = self._admit(db)
        try:
            with self.database.read() as db:
                outcome = self.tool.run(self._context(db, approval), run_with)
                result = await outcome if isinstance(outcome, Awaitable) else outcome
        except Exception:  # Not a cancelled call: see the module's docstring.
            self._uncount()
            if approval is not None:
                async with self.database.transaction() as db:
                    inbox.give_back_approval(db, approval.approved.proposal_id)
            raise
        async with self.database.transaction() as db:
            return result, self._record(db, result)

    def _admit(self, db: sqlite3.Connection) -> tuple[inbox.Taken | None, Any]:
        """Counts the call, and takes its approval if it needs one. Gives the approval and the
        arguments to run: an approved call runs with what the Owner approved (their text, if they
        edited it), checked by the strict input again. Raising rolls it back."""
        tool, grant = self.tool, self.grant
        # Taken for an On tool too: one the Owner set On while this approved call waited.
        approval = inbox.take_approval(
            db,
            task_id=grant.task_id,
            thread_id=grant.thread_id,
            tool=tool.name,
            arguments=self.arguments.model_dump_json(),
            now=timestamp(self.clock()),
        )
        if approval is None and private_reads.closes(tool, private_reads.sources(db, grant)):
            to = tool.outbound.name if tool.outbound is not None else tool.name
            line = private_reads.skipped_line(tool.name, to)
            if tool.outbound is not None and tool.outbound.closed_line is not None:
                line = tool.outbound.closed_line
            _say_once(grant, line)
            raise CallRefused("closed", private_reads.closed_words(tool.name, to))
        if approval is None and tool.proposal is not None:
            raise CallRefused("not-approved", NOT_APPROVED.format(tool=tool.name))
        run_with = self.arguments
        if approval is not None and approval.approved.edited:
            run_with = _checked(tool, approval.arguments)
        grant.calls[tool.name] += 1
        return approval, run_with

    def _uncount(self) -> None:
        # An approved call that failed didn't use its approval up: it may be called again.
        if self.tool.proposal is not None:
            self.grant.calls[self.tool.name] -= 1

    def _context(self, db: sqlite3.Connection, approval: inbox.Taken | None) -> ToolContext:
        return ToolContext(
            task_id=self.grant.task_id,
            thread_id=self.grant.thread_id,
            db=db,
            clock=self.clock,
            add_answer_line=self.grant.add_answer_line,
            database=self.database,
            state=self.state,
            approved=None if approval is None else approval.approved,
            call_id=self.call_id,
        )

    def _record(self, db: sqlite3.Connection, result: ToolResult) -> set[str]:
        """Once the call worked: a private read is recorded before its result goes back."""
        if _read_private(self.tool, result):
            private_reads.record(db, self.grant, self.tool)
        return private_reads.sources(db, self.grant)


def _checked(tool: GatewayTool[Any], arguments: str) -> Any:
    try:
        return tool.input.model_validate_json(arguments)
    except ValidationError as error:
        raise CallRefused("bad-arguments", validation_words(error)) from None


def _read_private(tool: GatewayTool[Any], result: ToolResult) -> bool:
    """One that found nothing of the Owner's handed nothing private to the model."""
    return tool.private_read and not result.found_nothing


def _say_once(grant: Grant, line: str) -> None:
    if line not in grant.answer_lines:
        grant.add_answer_line(line)


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… (cut to {limit} characters)"
