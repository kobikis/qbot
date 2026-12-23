"""qbot's own tools, as the agent sees them: each one is served by the gateway.

At the start of a Task the agent asks the gateway which tools it may use (`/tools/list`) and
builds a LangChain tool for each from the JSON schema it is given. A call is `/tools/call`, with
the model's id for it; the gateway checks the arguments against its strict schema and its caps,
runs the tool in the app, and answers with content blocks. So the agent holds no tool code of
its own, and an area adds a tool without the agent's image changing (see `qbot.gateway.tools`).

The gateway also says which tools are closed after a private read (ADR-0004): at the start, and
after each call (with whether that call was a private read). That reaches the agent's middleware
as the tool message's artifact (`qbot.agent.private_reads`); the model never sees it.
"""

from dataclasses import dataclass, field
from typing import Any

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, StructuredTool, ToolException

from qbot.agent.gateway_client import GatewayClient, GatewayRefused


def _content(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The gateway's blocks as LangChain content blocks: text, and images as base64."""
    content: list[dict[str, Any]] = []
    for block in blocks:
        if block.get("type") == "text":
            content.append({"type": "text", "text": str(block.get("text", ""))})
        elif block.get("type") == "image":
            content.append(
                {
                    "type": "image",
                    "base64": str(block.get("base64", "")),
                    "mime_type": str(block.get("mime_type", "")),
                }
            )
    return content


def _tool(gateway: GatewayClient, spec: dict[str, Any]) -> BaseTool:
    name = str(spec["name"])

    async def call(
        runtime: ToolRuntime[None, dict[str, Any]], **arguments: Any
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        # The model's id for the call goes with it: a resumed Task re-runs the step under way
        # with the same id, and a tool that mustn't act twice answers as it did the first time.
        payload: dict[str, Any] = {"name": name, "arguments": arguments}
        if isinstance(runtime.tool_call_id, str) and runtime.tool_call_id:
            payload["call_id"] = runtime.tool_call_id
        try:
            answer = await gateway.call("/tools/call", payload)
        except GatewayRefused as refused:
            raise ToolException(f"Refused: {refused.detail}") from refused
        reads = {
            "private_read": answer.get("private_read") is True,
            "closed": _names(answer.get("closed")),
        }
        return _content(answer["content"]), reads

    return StructuredTool(
        name=name,
        description=str(spec["description"]),
        args_schema=dict(spec["parameters"]),
        coroutine=call,
        handle_tool_error=True,
        response_format="content_and_artifact",
    )


def _names(found: Any) -> list[str]:
    return [str(name) for name in found] if isinstance(found, list) else []  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


@dataclass(frozen=True)
class GatewayTools:
    """qbot's tools for this run; `needs_approval`, those the agent pauses before
    (`interrupt_on`: each call waits for the Owner in the Inbox); `closed`, those closed after
    a private read as the run starts; `searchable`, those the model finds with `tool_search`
    rather than being given up front (`qbot.agent.tool_search`)."""

    tools: list[BaseTool]
    needs_approval: list[str]
    closed: list[str]
    searchable: list[str] = field(default_factory=list[str])


async def gateway_tools(gateway: GatewayClient) -> GatewayTools:
    answer = await gateway.call("/tools/list", {})
    specs: list[dict[str, Any]] = answer["tools"]
    return GatewayTools(
        tools=[_tool(gateway, spec) for spec in specs],
        needs_approval=[str(spec["name"]) for spec in specs if spec.get("approval") is True],
        closed=_names(answer.get("closed")),
        searchable=[str(spec["name"]) for spec in specs if spec.get("searchable") is True],
    )
