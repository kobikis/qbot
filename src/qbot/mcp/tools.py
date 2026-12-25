"""An MCP connection's tools as gateway tools (`qbot.gateway.tools`), built at runtime from what
the Owner set (ADR-0004). This is how they meet the rest of qbot's rules:

- **Off** tools, and tools waiting for the Owner's review (new, changed, gone), aren't built, so
  the agent never sees them and the gateway has no such tool.
- **Ask** tools carry a `proposal`: each call is a Proposal in the Inbox (qbot#8) showing the
  connection, the tool and the arguments exactly as they will be sent (a mail as mail, with
  nothing left out: `qbot.mcp.mail`), and the gateway makes the call only once the Owner approves
  it. One that is a read may offer "Always allow" (`may_always`).
- **On** tools run when the agent calls them.
- Every tool is `outbound` (its arguments go to the server's operator) and a `private_read` held
  by that operator (what it answers may be the Owner's mail or calendar): after a private read
  of anything another operator holds, On tools close (`qbot.gateway.private_reads`), unless the
  Owner let the connection receive what qbot has read. A connection the Owner said answers
  public data (prices, news, web search) isn't a private read: calling it closes nothing
  (qbot#82).
- Every tool is `searchable`: the model loads it with `tool_search` (`qbot.agent.tool_search`).

**Arguments** are a JSON object checked against the tool's input schema's top level (required
fields, types, no unknown fields when the schema forbids them) and capped. The checked arguments
are bound to the connection's server and to the tool's reviewed definition (`binding`), which the
agent never sees: an approval made for one server, or for a definition the Owner has since
re-reviewed, matches no later call.

The server's description reaches the model marked as the server's words, and its answers as
external content.
"""

import json
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar, cast

from pydantic import JsonValue, model_validator

from qbot.gateway.tools import (
    GatewayTool,
    NotProposable,
    Outbound,
    ProposalKind,
    ProposalText,
    ToolContext,
    ToolInput,
    ToolResult,
)
from qbot.mcp import mail
from qbot.mcp.definitions import Definition, canonical, model_name, one_line

# The longest an Ask call's arguments may be, as JSON: shown whole in the Inbox, never cut.
ASK_ARGUMENTS_LIMIT = 3000
ON_ARGUMENTS_LIMIT = 20_000
MAX_CALLS_PER_TASK = 20
DESCRIPTION_FOR_MODEL = 1500

_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
    "null": (type(None),),
}


def _type_fits(value: Any, wanted: Any) -> bool:
    names = (
        [wanted]
        if isinstance(wanted, str)
        else cast(list[Any], wanted)
        if isinstance(wanted, list)
        else []
    )
    if not names:
        return True
    for name in names:
        kinds = _JSON_TYPES.get(str(name))
        if kinds is None:
            return True
        if isinstance(value, bool) and name in ("integer", "number"):
            continue
        if isinstance(value, kinds):
            return True
    return False


def arguments_problem(tool: str, schema: dict[str, Any], arguments: Any, limit: int) -> str | None:
    """Why `arguments` don't fit the tool's input schema (its top level), if they don't."""
    if not isinstance(arguments, dict):
        return f"{tool} takes a JSON object of arguments."
    given = cast(dict[str, Any], arguments)
    if len(canonical(given)) > limit:
        return f"{tool}'s arguments can be at most {limit:,} characters as JSON."
    properties_value: Any = schema.get("properties")
    properties = (
        cast(dict[str, Any], properties_value) if isinstance(properties_value, dict) else {}
    )
    required_value: Any = schema.get("required")
    required = (
        [r for r in cast(list[Any], required_value)] if isinstance(required_value, list) else []
    )
    missing = [str(name) for name in required if name not in given]
    if missing:
        return f"{tool} needs {', '.join(missing[:5])}."
    if schema.get("additionalProperties") is False:
        unknown = [name for name in given if name not in properties]
        if unknown:
            return f"{tool} takes no argument named {one_line(unknown[0], 64)}."
    for name, value in given.items():
        spec: Any = properties.get(name)
        if isinstance(spec, dict) and not _type_fits(value, cast(dict[str, Any], spec).get("type")):
            return f"{tool}'s {one_line(name, 64)} has the wrong type."
    return None


def _sorted(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _sorted(v) for k, v in sorted(cast(dict[str, Any], value).items())}
    if isinstance(value, list):
        return [_sorted(v) for v in cast(list[Any], value)]
    return value


class McpArguments(ToolInput):
    """A call's arguments, checked and bound (see the module's docstring). Subclassed per tool."""

    arguments: dict[str, JsonValue]
    binding: str

    tool_name: ClassVar[str] = ""
    input_schema: ClassVar[dict[str, Any]] = {}
    bound_to: ClassVar[str] = ""
    limit: ClassVar[int] = ON_ARGUMENTS_LIMIT

    @model_validator(mode="before")
    @classmethod
    def _checked(cls, data: Any) -> Any:
        problem = arguments_problem(cls.tool_name, cls.input_schema, data, cls.limit)
        if problem is not None:
            raise ValueError(problem)
        return {"arguments": _sorted(data), "binding": cls.bound_to}

    @classmethod
    def model_json_schema(cls, *args: Any, **kwargs: Any) -> dict[str, Any]:  # pyright: ignore[reportIncompatibleMethodOverride]
        # What the agent sees: the server's own input schema.
        return cls.input_schema


def input_for(definition: Definition, *, binding: str, ask: bool) -> type[McpArguments]:
    return cast(
        type[McpArguments],
        type(
            "McpArguments",
            (McpArguments,),
            {
                "tool_name": definition.name,
                "input_schema": definition.input_schema,
                "bound_to": binding,
                "limit": ASK_ARGUMENTS_LIMIT if ask else ON_ARGUMENTS_LIMIT,
            },
        ),
    )


def _describe_for(connection: str, host: str, tool: str, usable: Callable[[], str | None]):
    def describe(_: ToolContext, args: McpArguments) -> ProposalText:
        why_not = usable()
        if why_not is not None:
            raise NotProposable(why_not)
        as_mail = mail.as_mail(connection, host, tool, args.arguments)
        if as_mail is not None:
            title, detail = as_mail
            return ProposalText(title=title, detail=detail)
        return ProposalText(
            title=f"Call {tool} on {connection}",
            detail=(
                f"Connection: {connection} ({host})\nTool: {tool}\n"
                "Arguments, exactly as they will be sent:\n"
                + json.dumps(args.arguments, indent=2, ensure_ascii=False)
            ),
        )

    return describe


ASK_LABEL = "MCP call"
MAIL_LABEL = "Email"


def _ask_kind(
    connection: str, host: str, tool: str, usable: Callable[[], str | None], read: bool
) -> ProposalKind[McpArguments]:
    describe = _describe_for(connection, host, tool, usable)
    if mail.is_mail(host, tool):
        return ProposalKind(
            id="email", label=MAIL_LABEL, describe=describe, approve=mail.approve_word(tool)
        )
    return ProposalKind(id="mcp_call", label=ASK_LABEL, describe=describe, may_always=read)


def gateway_tool(
    *,
    connection: str,
    host: str,
    operator: str,
    may_receive_reads: bool,
    public_answers: bool,
    definition: Definition,
    ask: bool,
    read: bool,
    binding: str,
    run: Callable[[ToolContext, McpArguments], Awaitable[ToolResult]],
    usable: Callable[[], str | None],
) -> GatewayTool[McpArguments]:
    description = one_line(definition.description, DESCRIPTION_FOR_MODEL) or "(No description.)"
    return GatewayTool(
        name=model_name(connection, definition.name),
        description=(
            f"{description}\n\n(Tool {definition.name} of the MCP connection {connection}: the "
            "description is the server's own words.)"
        ),
        step=f"Using {connection}: {definition.name}",
        input=input_for(definition, binding=binding, ask=ask),
        run=run,
        max_calls_per_task=MAX_CALLS_PER_TASK,
        proposal=_ask_kind(connection, host, definition.name, usable, read) if ask else None,
        # What a server answers may be the Owner's (mail, files), unless they said it is public.
        private_read=not public_answers,
        outbound=Outbound(name=connection, operator=operator, may_receive_reads=may_receive_reads),
        # A connection may have a hundred tools: the model searches for the ones it needs.
        searchable=True,
    )
