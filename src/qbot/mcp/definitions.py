"""An MCP tool's definition as qbot keeps, compares and shows it (ADR-0004), and the names it
goes by. Everything here is pure: what a server lists is untrusted text, so it is checked and
capped before anything else sees it.

A **definition** is what the Owner reviews and pins: the tool's name, its description (cut to
`DESCRIPTION_LIMIT`), its input schema, and MCP's `readOnlyHint` and `destructiveHint`. Two
definitions are the same when their canonical JSON is (`canonical`), so key order never counts as
a change, and `version` names one in a few characters.

A tool is a **read** only when the server marks it `readOnlyHint` (and not `destructiveHint`);
anything else is an **action**. The Owner may relabel a tool by hand.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Literal, cast

type Kind = Literal["read", "action"]
type Switch = Literal["off", "ask", "on"]
SWITCHES: tuple[Switch, ...] = ("off", "ask", "on")
KINDS: tuple[Kind, ...] = ("read", "action")

# An MCP tool's name as the spec allows it, and as qbot takes it: printable, no spaces.
TOOL_NAME = re.compile(r"^[A-Za-z0-9_.\-/]{1,128}$")
DESCRIPTION_LIMIT = 1000
# The most of a tool's input schema qbot takes, as JSON. A larger one makes the tool unusable.
SCHEMA_LIMIT = 16_000
# The model's tool names (qbot.gateway.tools): snake_case, at most 64 characters.
MODEL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# A connection's name: lowercase words joined by single hyphens, short enough that its tools'
# names fit the model and its secrets' names fit the Keychain.
CONNECTION_NAME = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
CONNECTION_NAME_LIMIT = 24
# How many tools of one server qbot keeps.
MAX_TOOLS = 200


@dataclass(frozen=True)
class Definition:
    name: str
    description: str
    input_schema: dict[str, Any]
    read_only: bool
    destructive: bool

    def as_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
            "readOnlyHint": self.read_only,
            "destructiveHint": self.destructive,
        }

    @property
    def kind(self) -> Kind:
        """What the server says it is: a read only with `readOnlyHint` (and not destructive)."""
        return "read" if self.read_only and not self.destructive else "action"


def canonical(value: Any) -> str:
    """JSON with every object's keys sorted and no spaces: how definitions are compared."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def version(definition: Definition) -> str:
    """A short name for exactly this definition: the card sends it back, so a switch is set on
    the definition the Owner saw."""
    return hashlib.sha256(canonical(definition.as_json()).encode()).hexdigest()[:16]


def plain(text: str, limit: int) -> str:
    """Untrusted text as plain text: no control characters but line breaks and tabs, cut."""
    cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", text).strip()
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def one_line(text: str, limit: int) -> str:
    return plain(re.sub(r"\s+", " ", text), limit)


def checked(value: Any) -> Definition | None:
    """A tool as a server listed it, checked: None if it isn't one qbot can keep (no name, a
    name with spaces, a schema that isn't a JSON object)."""
    if not isinstance(value, dict):
        return None
    tool = cast(dict[str, Any], value)
    name: Any = tool.get("name")
    if not isinstance(name, str) or not TOOL_NAME.match(name):
        return None
    description: Any = tool.get("description")
    schema: Any = tool.get("inputSchema")
    if not isinstance(schema, dict):
        return None
    annotations: Any = tool.get("annotations")
    hints = cast(dict[str, Any], annotations) if isinstance(annotations, dict) else {}
    return Definition(
        name=name,
        description=plain(description, DESCRIPTION_LIMIT) if isinstance(description, str) else "",
        input_schema=cast(dict[str, Any], schema),
        read_only=hints.get("readOnlyHint") is True,
        destructive=hints.get("destructiveHint") is True,
    )


def from_json(text: str) -> Definition:
    """A definition as qbot stored it (`as_json`)."""
    value: dict[str, Any] = json.loads(text)
    return Definition(
        name=value["name"],
        description=value["description"],
        input_schema=value["inputSchema"],
        read_only=value["readOnlyHint"],
        destructive=value["destructiveHint"],
    )


def stored(definition: Definition) -> str:
    return canonical(definition.as_json())


def _snake(name: str) -> str:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")


def model_name(connection: str, tool: str) -> str:
    """The name the model calls a connection's tool by: `<connection>__<tool>` in snake_case
    (`linear` + `listIssues` → `linear__list_issues`)."""
    return f"{connection.replace('-', '_')}__{_snake(tool)}"


def name_problem(connection: str, tool: str) -> str | None:
    """Why the model can't be offered the tool by name, if it can't."""
    name = model_name(connection, tool)
    if not _snake(tool) or not MODEL_NAME.match(name):
        return (
            f"Its name doesn't fit the model: as {name} it would be {len(name)} characters "
            "of letters, digits and _, and the model takes at most 64."
        )
    return None


def schema_problem(definition: Definition) -> str | None:
    """Why the model can't be offered the tool by its input schema, if it can't."""
    schema = definition.input_schema
    if schema.get("type", "object") != "object":
        return "Its input isn't a JSON object, which is all qbot passes to a tool."
    if len(canonical(schema)) > SCHEMA_LIMIT:
        return f"Its input schema is over {SCHEMA_LIMIT:,} characters, more than qbot takes."
    return None


def connection_name_problem(name: str) -> str | None:
    if not name.strip():
        return "Give the connection a name."
    if len(name) > CONNECTION_NAME_LIMIT:
        return (
            f"A connection's name can be at most {CONNECTION_NAME_LIMIT} characters, so its "
            "tools' names fit the model."
        )
    if not CONNECTION_NAME.match(name):
        return (
            "A connection's name may hold only lowercase letters, digits and single hyphens, "
            "such as gmail or team-tasks."
        )
    return None
