"""How a Reply reaches Gmail: the Gmail connection (found by its host, as Watches find it) and the
arguments qbot sends its `reply` and `create_draft` tools.

The argument shapes are qbot's choice, kept here in one place (qbot#58): both tools get
`{"threadId", "to", "subject", "body"}`, all strings. `to` is the To header as the Owner saw it
in the Inbox (addresses separated by commas), so what is sent is exactly what was shown. The fake
Gmail in the tests (`tests/support/fake_mcp.py`, `gmail_tools()`) lists the same shapes.
"""

from typing import Any, Literal, Protocol

from qbot.gateway.operators import mcp_operator
from qbot.mcp.client import CallResult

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
        self, host: str, tool: str, arguments: dict[str, Any]
    ) -> CallResult | None: ...


def arguments(*, thread_id: str, to: str, subject: str, body: str) -> dict[str, str]:
    """What qbot sends Gmail's `reply` (Send) and `create_draft` (Save as draft)."""
    return {"threadId": thread_id, "to": to, "subject": subject, "body": body}
