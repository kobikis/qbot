"""Private-read closing (ADR-0004), enforced by the gateway for every call.

Once a Task has read something private, a call that would carry it out of qbot to someone else is
refused for the rest of the Task: a prompt injection could put what was read into its arguments
(or a web page's URL). The agent is assumed hijacked (ADR-0001), so this is the rule; the agent's
own middleware (`qbot.agent.private_reads`) only keeps the model from seeing what is closed.

**What counts as a private read:** a successful call of a gateway tool with `private_read=True`
(a Note, a List, recalled Memory, mail or calendar through MCP, GitHub). Facts are the Owner's
instructions, not a private read. A call that found nothing of the Owner's
(`ToolResult.found_nothing`: no Note or earlier Task matched) handed the model nothing private,
so it isn't one (qbot#72): a Task that looked and found nothing keeps the Browser and its
searches. A Task whose Conversation read something private starts as having read it
(`Grant.read_private`, qbot#7), as the Owner's own data.

**Who holds it:** the Owner's own data is held by nobody outside qbot (`OWNER_DATA`). A private
read by an outbound tool (an MCP read) is held by that tool's operator, which already has it.

**What closes:** a tool with `outbound=Outbound(...)` (an On tool of an MCP connection, a web-page
fetch, GitHub) once anything the Task read is held by someone other than its operator. A web page
(`operator=None`) is whoever the call names, so it closes after every private read. Never closed:
- a tool the Owner said may receive what qbot read (`may_receive_reads=True`);
- an Ask tool (`proposal=`): the Owner sees every call before it runs (ADR-0003);
- qbot's own tools, which send nothing out.

**The model call** is outbound too when it carries Anthropic's own tools (web fetch, web search…,
run on Anthropic's side): after a private read the gateway refuses such a call.

A refused call reaches the model as words (`closed_words`), and the Owner gets a line under the
answer, once per tool (`skipped_line`). What a Task read is kept in `task_private_reads`, so the
closing lasts across the Task's runs and a restart. A Task handed another Task's answer (Save as
skill's drafting Task) starts as having read what that Task read (`carry`).
"""

import sqlite3
from collections.abc import Iterable
from typing import Any, cast

from qbot.gateway.grants import Grant
from qbot.gateway.tools import GatewayTool

# Who holds a read of the Owner's own data: nobody outside qbot. No operator is ''.
OWNER_DATA = ""

MODEL_TOOLS_CLOSED = (
    "This Task has read the Owner's private data, so its model call can't carry Anthropic's own "
    "tools ({tools}): they could send what was read to a web page."
)


def closed_words(tool: str, to: str) -> str:
    """What the model reads when it calls a closed tool (ported from software-factory)."""
    return (
        f"{tool} ({to}) exists, but a safety rule closed it for the rest of this Task: the Task "
        f"has read the Owner's private data, and the Owner hasn't said {to} may receive what "
        "qbot has read. The tool isn't missing, so never say it is or that you can't do what it "
        f"does. Answer without it, and say in your answer that {to} was skipped."
    )


def skipped_line(tool: str, to: str) -> str:
    """The line under the answer for a call refused by the closing (software-factory #257)."""
    return f"Skipped {to} ({tool}): closed after a private read"


def source(tool: GatewayTool[Any]) -> str:
    """Who holds what `tool` read: its operator for an outbound read, else the Owner's own."""
    if tool.outbound is not None and tool.outbound.operator is not None:
        return tool.outbound.operator
    return OWNER_DATA


def record(db: sqlite3.Connection, grant: Grant, tool: GatewayTool[Any]) -> None:
    """Notes that the Task just read something private with `tool` (call it once the call
    worked, in the call's transaction)."""
    db.execute(
        "INSERT OR IGNORE INTO task_private_reads (task_id, source) VALUES (?, ?)",
        (grant.task_id, source(tool)),
    )
    grant.read_private = True


def note_read_before(db: sqlite3.Connection, grant: Grant) -> None:
    """Records that the Task started as having read the Owner's own data (its Conversation's
    flag), so the Task's record is whole for `carry` (call it as a run starts)."""
    if grant.read_private_before:
        db.execute(
            "INSERT OR IGNORE INTO task_private_reads (task_id, source) VALUES (?, ?)",
            (grant.task_id, OWNER_DATA),
        )


def carry(db: sqlite3.Connection, *, source_task: str, task: str) -> None:
    """`task` starts as having read what `source_task` read, held by the same operators: it is
    handed `source_task`'s answer (a Save as skill drafting Task, `qbot.skills.proposals`)."""
    db.execute(
        "INSERT OR IGNORE INTO task_private_reads (task_id, source) "
        "SELECT ?, source FROM task_private_reads WHERE task_id = ?",
        (task, source_task),
    )


def sources(db: sqlite3.Connection, grant: Grant) -> set[str]:
    """Who holds what the Task has read so far (empty: nothing private)."""
    rows = db.execute(
        "SELECT source FROM task_private_reads WHERE task_id = ?", (grant.task_id,)
    ).fetchall()
    found = {str(row[0]) for row in rows}
    if grant.read_private_before:
        found.add(OWNER_DATA)
    return found


def closes(tool: GatewayTool[Any], held_by: set[str]) -> bool:
    """Whether `tool` is closed for a Task whose private reads are held by `held_by`."""
    out = tool.outbound
    if out is None or out.may_receive_reads or tool.proposal is not None:
        return False
    return any(holder != out.operator for holder in held_by)


def closed(tools: Iterable[GatewayTool[Any]], held_by: set[str]) -> list[str]:
    """The names of the closed tools, sorted."""
    return sorted(tool.name for tool in tools if closes(tool, held_by))


def model_tools(body: dict[str, Any]) -> list[str]:
    """The types of Anthropic's own tools in a model call's body (`web_fetch_20250910`…): any
    tool with a type other than `custom`. qbot's tools are plain (no type)."""
    found: list[str] = []
    tools: Any = body.get("tools")
    if isinstance(tools, list):
        for tool in cast(list[Any], tools):
            if isinstance(tool, dict):
                kind: Any = cast(dict[str, Any], tool).get("type")
                if kind is not None and kind != "custom":
                    found.append(str(kind)[:64])
    return found
