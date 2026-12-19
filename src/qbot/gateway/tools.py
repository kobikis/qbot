"""Gateway tools: how qbot's own tools reach the agent (ADR-0002), checked strictly and capped.

**To add one** (an area such as notes or to-dos), write `src/qbot/<area>/gateway_tools.py`:

    class SearchNotes(ToolInput):
        query: Annotated[str, Field(min_length=1, max_length=200)]
        limit: Annotated[int, Field(ge=1, le=10)] = 5

    def _search(ctx: ToolContext, args: SearchNotes) -> ToolResult:
        rows = ctx.db.execute(...)          # the app's database, in this call's transaction
        return ToolResult(text=...)

    tools = [
        GatewayTool(
            name="search_notes",
            description="Search the Owner's Notes ...",   # what the model reads
            step="Searching your notes",                   # what the Owner sees while it runs
            input=SearchNotes,
            run=_search,
            max_calls_per_task=10,
        )
    ]

`discover_tools()` finds every area's `tools` list; nothing shared is edited. The agent learns the
tools from the gateway at the start of each Task, so its image doesn't change.

**What the gateway enforces for every tool:**
- the arguments must match `input` exactly: `ToolInput` is strict (no type coercion), forbids
  unknown fields and is frozen. Put a length or range bound on every field;
- `max_calls_per_task`: past it, a call is refused and the model is told so;
- `max_result_chars`: a longer text result is cut, saying so;
- a refusal or validation error goes back to the model as words, never echoing what it sent.

**Safe to run twice.** When the agent stops mid-Task the Task resumes from its last checkpoint and
the step that was under way runs again from its start, so a tool may be called again with the same
arguments after it already ran (qbot#6). Make a write idempotent, or check for what it already did.

A tool that reads the Owner's private data (Notes, Lists, Memory) sets `private_read=True`
(ADR-0004): a Task that called it has made a private read.

A tool's `run` gets a `ToolContext`: the Task, the app's database connection (committed when the
call ends), the clock, and `add_answer_line` for a line the app shows under the answer. A tool
that writes Owner data only ever proposes, or makes one of the capped automatic adds (ADR-0002).
"""

import importlib
import inspect
import pkgutil
import re
import sqlite3
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from importlib.util import find_spec
from types import ModuleType
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from qbot.deps import Clock

TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MAX_CALLS_LIMIT = 100
DEFAULT_MAX_RESULT_CHARS = 20_000
MAX_DESCRIPTION = 2000


class ToolInput(BaseModel):
    """The base of every gateway tool's arguments: strict, no extra fields, frozen."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True, frozen=True)


@dataclass(frozen=True)
class ToolImage:
    mime_type: str
    base64: str


@dataclass(frozen=True)
class ToolResult:
    """What the model gets back: text, and any images (as image content for the model)."""

    text: str
    images: tuple[ToolImage, ...] = ()


@dataclass(frozen=True)
class ToolContext:
    task_id: str
    thread_id: str
    db: sqlite3.Connection
    clock: Clock
    add_answer_line: Callable[[str], None]


type ToolRun[I] = Callable[[ToolContext, I], ToolResult | Awaitable[ToolResult]]


class ToolDefinitionError(Exception):
    """A gateway tool is defined unsafely. qbot doesn't start."""


@dataclass(frozen=True)
class GatewayTool[I: ToolInput]:
    name: str
    description: str
    step: str
    input: type[I]
    run: ToolRun[I]
    max_calls_per_task: int
    max_result_chars: int = DEFAULT_MAX_RESULT_CHARS
    # True when a call reads something private of the Owner's (a Note, a List, recalled Memory):
    # ADR-0004's private read, after which #14 closes other operators' tools for the Task.
    private_read: bool = False
    parameters: dict[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not TOOL_NAME.match(self.name):
            raise ToolDefinitionError(f"A gateway tool's name is snake_case: {self.name!r}.")
        if not (inspect.isclass(self.input) and issubclass(self.input, ToolInput)):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ToolDefinitionError(f"{self.name}: its input must subclass ToolInput.")
        config = self.input.model_config
        if config.get("extra") != "forbid" or config.get("strict") is not True:
            raise ToolDefinitionError(f"{self.name}: its input must stay strict, extra='forbid'.")
        if not 1 <= self.max_calls_per_task <= MAX_CALLS_LIMIT:
            raise ToolDefinitionError(f"{self.name}: max_calls_per_task is 1 to {MAX_CALLS_LIMIT}.")
        if not 1 <= len(self.description) <= MAX_DESCRIPTION or not self.step.strip():
            raise ToolDefinitionError(f"{self.name}: it needs a description and a step.")
        object.__setattr__(self, "parameters", self.input.model_json_schema())

    def spec(self) -> dict[str, Any]:
        """How the agent sees it (`/tools/list`)."""
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


class ToolRegistry:
    def __init__(self, tools: Iterable[GatewayTool[Any]] = ()) -> None:
        self._tools: dict[str, GatewayTool[Any]] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ToolDefinitionError(f"Two gateway tools are named {tool.name}.")
            self._tools[tool.name] = tool

    def get(self, name: str) -> GatewayTool[Any] | None:
        return self._tools.get(name)

    def all(self) -> list[GatewayTool[Any]]:
        return [self._tools[name] for name in sorted(self._tools)]

    def steps(self) -> dict[str, str]:
        """Each tool's step words, by name, for the Owner's progress line."""
        return {tool.name: tool.step for tool in self._tools.values()}


def _area_modules(package: ModuleType) -> list[str]:
    names: list[str] = []
    for module in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        name = f"{package.__name__}.{module.name}.gateway_tools"
        if module.ispkg and find_spec(name) is not None:
            names.append(name)
    return names


def discover_tools(package: ModuleType | None = None) -> ToolRegistry:
    """Every area's `gateway_tools.tools`, under `package` (qbot by default)."""
    if package is None:
        import qbot

        package = qbot
    found: list[GatewayTool[Any]] = []
    for name in _area_modules(package):
        tools: object = getattr(importlib.import_module(name), "tools", [])
        if not isinstance(tools, list):
            raise ToolDefinitionError(f"{name}.tools must be a list of GatewayTool.")
        for tool in tools:  # pyright: ignore[reportUnknownVariableType]
            if not isinstance(tool, GatewayTool):
                raise ToolDefinitionError(f"{name}.tools must be a list of GatewayTool.")
            found.append(tool)  # pyright: ignore[reportUnknownArgumentType]
    return ToolRegistry(found)
