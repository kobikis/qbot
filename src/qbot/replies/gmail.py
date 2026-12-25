"""How a Reply reaches Gmail: the Gmail connection (found by its host, as Watches find it) and the
arguments qbot sends its `reply` and `create_draft` tools.

The argument shapes are Gmail's own (qbot#58, corrected in qbot#119), kept here in one place: both
tools take `to` as a list of plain addresses, `reply` the `messageId` it answers and no subject (a
sent reply keeps the thread's own), and `create_draft` a `subject` and `replyToMessageId`. Gmail
refuses a call with any other field, and so does the tests' fake (`tests/support/fake_mcp.py`,
`gmail_tools()`).
"""

import re
from email.utils import getaddresses
from typing import Any, Literal, Protocol

from qbot.gateway.operators import mcp_operator
from qbot.gateway.tools import ToolContext
from qbot.mcp.client import CallResult
from qbot.mcp.confirmations import Lines
from qbot.mcp.service import Asking

GMAIL_HOST = "gmailmcp.googleapis.com"
GMAIL_URL = f"https://{GMAIL_HOST}/mcp/v1"
GMAIL_OPERATOR = mcp_operator(GMAIL_URL)
SEND_TOOL = "reply"
DRAFT_TOOL = "create_draft"
TOOLS = (SEND_TOOL, DRAFT_TOOL)


class Connections(Protocol):
    """What a Reply needs of `qbot.mcp.service.McpConnections` (`app.state.mcp`)."""

    def approvable(self, host: str, tool: str) -> Literal["yes", "off", "not-connected"]: ...

    async def call_approved(
        self,
        ctx: ToolContext,
        host: str,
        tool: str,
        arguments: dict[str, Any],
        lines: Lines,
    ) -> CallResult | Asking | None: ...


_ADDRESS = re.compile(r"[^\s@<>,;:\"]+@[^\s@<>,;:\"]+")


def addresses(to: str) -> list[str] | None:
    """The plain addresses in a To header, as the Owner sees it ("Dana <dana@x.com>, a@x.com");
    None when it isn't a list of addresses."""
    found = [address for _, address in getaddresses([to])]
    if not found or any(_ADDRESS.fullmatch(address) is None for address in found):
        return None
    return found


def reply_arguments(*, message_id: str, to: list[str], body: str) -> dict[str, Any]:
    """What qbot sends Gmail's `reply` (Send)."""
    return {"messageId": message_id, "to": to, "body": body}


def draft_arguments(*, message_id: str, to: list[str], subject: str, body: str) -> dict[str, Any]:
    """What qbot sends Gmail's `create_draft` (Save as draft)."""
    return {"replyToMessageId": message_id, "to": to, "subject": subject, "body": body}
