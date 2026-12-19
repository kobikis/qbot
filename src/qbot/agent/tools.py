"""qbot's own tools, as the agent sees them: each one is served by the gateway.

At the start of a Task the agent asks the gateway which tools it may use (`/tools/list`) and
builds a LangChain tool for each from the JSON schema it is given. A call is `/tools/call`; the
gateway checks the arguments against its strict schema and its caps, runs the tool in the app, and
answers with content blocks. So the agent holds no tool code of its own, and an area adds a tool
without the agent's image changing (see `qbot.gateway.tools`).
"""

from typing import Any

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

    async def call(**arguments: Any) -> list[dict[str, Any]]:
        try:
            answer = await gateway.call("/tools/call", {"name": name, "arguments": arguments})
        except GatewayRefused as refused:
            raise ToolException(f"Refused: {refused.detail}") from refused
        return _content(answer["content"])

    return StructuredTool(
        name=name,
        description=str(spec["description"]),
        args_schema=dict(spec["parameters"]),
        coroutine=call,
        handle_tool_error=True,
    )


async def gateway_tools(gateway: GatewayClient) -> tuple[list[BaseTool], list[str]]:
    """qbot's tools, and the names of those the agent pauses before (`interrupt_on`): each call
    to one waits for the Owner's approval in the Inbox."""
    answer = await gateway.call("/tools/list", {})
    specs: list[dict[str, Any]] = answer["tools"]
    return (
        [_tool(gateway, spec) for spec in specs],
        [str(spec["name"]) for spec in specs if spec.get("approval") is True],
    )
