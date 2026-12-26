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

**Private reads and outbound routes** (ADR-0004, `qbot.gateway.private_reads`):
- A tool that reads the Owner's private data (Notes, Lists, Memory, mail through MCP, GitHub)
  sets `private_read=True`: a Task that called it has made a private read.
- A tool whose call sends its arguments out of qbot (an MCP connection's tool, a web-page fetch,
  GitHub) sets `outbound=Outbound(name=, operator=)`: the Owner's name for where it goes, and who
  receives it (`qbot.gateway.operators.mcp_operator(url)`; None for a web page, which is whoever
  the call names). After a private read the gateway refuses it for the rest of the Task, unless
  every private read so far came from that same operator, the Owner let it receive what qbot read
  (`may_receive_reads=True`), or it is an Ask tool (`proposal=`: the Owner sees every call).
- A private read by an outbound tool is held by its operator: it doesn't close that operator's
  other tools.
- A private-read call that found nothing of the Owner's (no Note matched) answers
  `ToolResult(..., found_nothing=True)`: nothing private reached the model, so it isn't a private
  read and closes nothing.

A tool's `run` gets a `ToolContext`: the Task, the app's database connection, the clock, and
`add_answer_line` for a line the app shows under the answer. A sync `run` runs in a worker thread
in a write transaction (`ctx.db`), committed when it returns. An async `run` never holds the write
lock while it awaits: its `ctx.db` is a read-only snapshot, and it writes in a short
`async with ctx.database.transaction()` of its own (`qbot.db`).

`ctx.state` is the app's `app.state`, where an area's app-side service lives (GitHub's
`app.state.github`). A tool that writes Owner data only ever proposes, or makes one of the capped
automatic adds (ADR-0002). A tool that can't do what was asked raises `ToolRefused(words)`: the
model gets the words as the call's error, and nothing is recorded for the call (no private read).

**A tool that needs the Owner's approval** (a Proposal kind: a Fact, a List value change, a
Skill…) also gets `proposal=ProposalKind(id=, label=, describe=)`:

    def _describe(ctx: ToolContext, args: ProposeFact) -> ProposalText:
        return ProposalText(title="Remember a Fact", detail=args.text)   # exactly what would happen

    GatewayTool(name="propose_fact", ..., run=_add_fact,
                proposal=ProposalKind(id="fact", label="Fact", describe=_describe))

The agent then pauses before each call to it (deepagents' `interrupt_on`, ADR-0003), the app puts
a Proposal in the Inbox with `describe`'s words (plain text), and `run` runs only when the Owner
approves, once: the gateway refuses any call to it that doesn't match an approved Proposal of
the same Task, so an agent that skips the pause gets nowhere. `describe` may raise
`NotProposable(reason)` (no such List, say): the model is told why and nothing reaches the Inbox.
Tools may share a kind (one label per kind id). See `qbot.inbox`.

**A Proposal the Owner may change before approving** (a Reply's body, qbot#55): a kind may name
one text field of the tool's input as `editable=Editable(field=, label=)` (a `str` field with a
`max_length`), and offer a second approve button, `second="Save as draft"`, beside `approve`:

    proposal=ProposalKind(id="reply", label="Reply", describe=_describe, approve="Send",
                          second="Save as draft", editable=Editable(field="body", label="Body"))

The web Inbox shows the field as a text box filled with what the agent wrote (so `describe`'s
detail leaves it out; Telegram and Slack show it under the detail as it is). Either button
approves. When the approved call runs, `run` gets the arguments with the Owner's text in that
field, checked again by the strict input, and `ctx.approved`: which button (`choice`, "approve"
or "second") and the agent's and the Owner's text. The agent still resumes with a plain approve
and calls the tool as it proposed it; the gateway swaps in the Owner's text (ADR-0003).

**A Question** (qbot#116, `qbot.questions`): a kind with `answer_max=` is one the Owner answers in
words rather than approves. `describe` words the question, with any `choices` to tap; the answer
reaches `run` as `ctx.approved.owner_text`, never in the arguments. Reject reads Skip. With
`choices_only=True` only a tap on one of the `choices` answers it, never the Owner's own words or
a message in the chat, and Reject stays Reject: it is a decision (`qbot.mcp.gateway_tools`).

**Runtime tools.** Tools the Owner adds while the app runs (an MCP connection's, `qbot.mcp`) come
from a source, `ToolRegistry.add_source(source)`: a callable the registry asks for its current
tools on every list and call, so a tool switched Off, removed or changed stops at once. A runtime
tool whose name clashes with a static one, or whose Proposal kind id has another label, is left
out.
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
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, ValidationError
from starlette.datastructures import State

from qbot.db import Database
from qbot.deps import Clock

TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MAX_CALLS_LIMIT = 100
DEFAULT_MAX_RESULT_CHARS = 20_000
MAX_DESCRIPTION = 2000


def validation_words(error: ValidationError) -> str:
    """What was wrong, by field, never repeating the value sent."""
    parts = [
        f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}"
        for e in error.errors(include_input=False, include_url=False)[:5]
    ]
    return "Those arguments don't fit: " + "; ".join(parts) + "."


class ToolInput(BaseModel):
    """The base of every gateway tool's arguments: strict, no extra fields, frozen."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True, frozen=True)


@dataclass(frozen=True)
class ToolImage:
    mime_type: str
    base64: str


@dataclass(frozen=True)
class ToolResult:
    """What the model gets back: text, and any images (as image content for the model).
    `found_nothing`: a private-read tool found nothing of the Owner's to hand back, so this call
    is no private read (`qbot.gateway.private_reads`)."""

    text: str
    images: tuple[ToolImage, ...] = ()
    found_nothing: bool = False


type Choice = Literal["approve", "second"]
"""Which approve button the Owner pressed: the kind's `approve`, or its `second`."""


@dataclass(frozen=True)
class Approved:
    """How the Owner approved the Proposal a call runs for (`ToolContext.approved`): which button,
    and, for a kind with an editable field, what the agent wrote there and what the Owner left
    there (what the call runs with). For a Question, `owner_text` is the Owner's answer. The
    decision is kept with the Proposal (`qbot.inbox.store.decision`)."""

    proposal_id: str
    choice: Choice
    agent_text: str | None = None
    owner_text: str | None = None

    @property
    def edited(self) -> bool:
        return self.agent_text is not None and self.owner_text != self.agent_text


@dataclass(frozen=True)
class ToolContext:
    """What a tool's `run` gets. A sync `run` runs in a worker thread, and `db` is a write
    transaction committed when it returns. An async `run` gets `db` as a read-only snapshot, and
    writes in `async with database.transaction()`, after any slow await (`qbot.db`)."""

    task_id: str
    thread_id: str
    db: sqlite3.Connection
    clock: Clock
    add_answer_line: Callable[[str], None]
    database: Database | None = None
    # The app's `app.state`: where an area keeps an app-side service its tools use (GitHub's
    # `app.state.github`, which reads the Owner's tokens from the Keychain). Never the agent's.
    state: State = field(default_factory=State)
    # For a call that runs an approved Proposal: how the Owner approved it. None otherwise.
    approved: Approved | None = None
    # The model's id for this call, when the agent sent one: the same when a resumed Task
    # re-runs the step that was under way, so a tool that mustn't act twice (the Browser's
    # click) can answer with what it did the first time.
    call_id: str | None = None


type RefusalKind = Literal[
    "unknown", "over-cap", "bad-arguments", "closed", "not-approved", "by-the-tool", "failed"
]
"""Why a call got no result (`qbot.gateway.tool_call`)."""


class CallRefused(Exception):
    """A tool call got no result: `words` go to the model as the call's error."""

    def __init__(self, kind: RefusalKind, words: str) -> None:
        super().__init__(words)
        self.kind: RefusalKind = kind
        self.words = words


class ToolRefused(CallRefused):
    """A tool couldn't do what was asked (GitHub isn't connected, or answered 404): `words` go to
    the model as the call's error. Nothing is recorded for the call: no private read."""

    def __init__(self, words: str) -> None:
        super().__init__("by-the-tool", words)


type ToolRun[I] = Callable[[ToolContext, I], ToolResult | Awaitable[ToolResult]]


@dataclass(frozen=True)
class ProposalText:
    """What the Owner sees in the Inbox: a one-line title and exactly what would happen, as plain
    text (the app cuts both: 120 characters for the title, 21,000 for the detail). `choices` are
    a Question's suggested answers."""

    title: str
    detail: str
    choices: tuple[str, ...] = ()


class NotProposable(Exception):
    """`describe` can't put this call to the Owner. The reason goes to the model, in words."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


type ProposalDescribe[I] = Callable[[ToolContext, I], ProposalText]

PROPOSAL_KIND_ID = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


@dataclass(frozen=True)
class Editable:
    """The one field of a Proposal's call the Owner may change before approving: `field` names a
    `str` field of the tool's input that has a `max_length`; `label` is its name ("Body")."""

    field: str
    label: str


BUTTON_WORD_LIMIT = 20


@dataclass(frozen=True)
class ProposalKind[I: ToolInput]:
    """Marks a gateway tool for approval. `id` names the kind (the Inbox filters by it), `label`
    is its name in the Inbox ("Fact"), `describe` words one call for the Owner, and `approve` is
    the Inbox's Approve button's word for it ("Remember"). `second` is a second approve button's
    word ("Save as draft"), and `editable` the field the Owner may edit first (see the module's
    docstring). `answer_max` makes it a Question: the most characters the Owner's answer may be.
    `choices_only`: it is one of `describe`'s choices, and nothing else. `may_always`: a Surface
    may offer "Always allow" too, which sets the tool On (a connection's read only, ADR-0004)."""

    id: str
    label: str
    describe: ProposalDescribe[I]
    approve: str = "Approve"
    second: str | None = None
    editable: Editable | None = None
    answer_max: int | None = None
    choices_only: bool = False
    may_always: bool = False


@dataclass(frozen=True)
class Outbound:
    """Where a gateway tool's calls go when they leave qbot (ADR-0004): `name` is the Owner's
    name for it ("Slack", in "Skipped Slack (post_message): …"); `operator` who runs the server
    (`mcp_operator(url)`), or None when it is whoever the call names (a web page);
    `may_receive_reads` when the Owner said it may receive what qbot has read. `closed_line`, if
    set, is the line under the answer when a call is refused by the closing, once for all the
    tools that share it, in place of the line naming each tool ("Skipped the Browser: …", whose
    tools only a new Conversation opens again)."""

    name: str
    operator: str | None
    may_receive_reads: bool = False
    closed_line: str | None = None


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
    proposal: ProposalKind[I] | None = None
    # True when a call reads something private of the Owner's (a Note, a List, recalled Memory,
    # mail): ADR-0004's private read, after which other operators' outbound tools close.
    private_read: bool = False
    # Set when a call sends its arguments out of qbot: it closes after a private read.
    outbound: Outbound | None = None
    # True when the model isn't given it up front but finds it with `tool_search`, as it does
    # an MCP connection's tools (`qbot.agent.tool_search`, qbot#80). The gateway runs it either way.
    searchable: bool = False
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
        if self.proposal is not None and (
            not PROPOSAL_KIND_ID.match(self.proposal.id)
            or not self.proposal.label.strip()
            or not 1 <= len(self.proposal.approve.strip()) <= 20
        ):
            raise ToolDefinitionError(
                f"{self.name}: its proposal kind needs a snake_case id, a label and an approve "
                "word."
            )
        object.__setattr__(self, "parameters", self.input.model_json_schema())
        if self.proposal is not None:
            self._check_second(self.proposal)
            self._check_editable(self.proposal)
            self._check_question(self.proposal)
        if self.outbound is not None and not self.outbound.name.strip():
            raise ToolDefinitionError(f"{self.name}: its outbound route needs a name.")
        if self.outbound is not None and self.outbound.operator == "":
            raise ToolDefinitionError(
                f"{self.name}: its outbound route needs an operator (None for a web page)."
            )

    def _check_second(self, proposal: ProposalKind[I]) -> None:
        if proposal.second is None:
            return
        word = proposal.second.strip()
        if not 1 <= len(word) <= BUTTON_WORD_LIMIT or word in (proposal.approve.strip(), "Reject"):
            raise ToolDefinitionError(
                f"{self.name}: its proposal kind's second button needs a word of its own, at "
                f"most {BUTTON_WORD_LIMIT} characters."
            )

    def _check_editable(self, proposal: ProposalKind[I]) -> None:
        if proposal.editable is not None and (
            not proposal.editable.label.strip() or self.edit_cap(proposal.editable.field) is None
        ):
            raise ToolDefinitionError(
                f"{self.name}: its editable field must be a string field of its input with a "
                "max_length, and have a label."
            )

    def _check_question(self, proposal: ProposalKind[I]) -> None:
        if proposal.choices_only and proposal.answer_max is None:
            raise ToolDefinitionError(f"{self.name}: only a question has choices to pick from.")
        if proposal.answer_max is not None and (
            proposal.answer_max < 1 or proposal.second is not None or proposal.editable is not None
        ):
            raise ToolDefinitionError(
                f"{self.name}: a question takes an answer of at least 1 character, and has no "
                "second button or editable field."
            )

    def edit_cap(self, name: str) -> int | None:
        """The `max_length` of the input's string field `name`; None if it isn't one."""
        if name not in self.input.model_fields:
            return None
        properties: dict[str, Any] = self.parameters.get("properties", {})
        found: dict[str, Any] = properties.get(name, {})
        cap = found.get("maxLength")
        return cap if found.get("type") == "string" and isinstance(cap, int) else None

    def spec(self) -> dict[str, Any]:
        """How the agent sees it (`/tools/list`). `approval` tells the agent to pause before each
        call (`interrupt_on`); the gateway enforces it whatever the agent does. `searchable`
        tells it to give the tool to the model only once the model searches for it."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
            "approval": self.proposal is not None,
            "searchable": self.searchable,
        }


type ToolSource = Callable[[], Iterable[GatewayTool[Any]]]


class ToolRegistry:
    def __init__(self, tools: Iterable[GatewayTool[Any]] = ()) -> None:
        self._tools: dict[str, GatewayTool[Any]] = {}
        labels: dict[str, str] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ToolDefinitionError(f"Two gateway tools are named {tool.name}.")
            if tool.proposal is not None:
                label = labels.setdefault(tool.proposal.id, tool.proposal.label)
                if label != tool.proposal.label:
                    raise ToolDefinitionError(
                        f"Proposal kind {tool.proposal.id} has two labels: {label}, "
                        f"{tool.proposal.label}."
                    )
            self._tools[tool.name] = tool
        self._labels = labels
        self._sources: list[ToolSource] = []

    def add_source(self, source: ToolSource) -> None:
        """Adds tools made at runtime, such as an MCP connection's On and Ask tools
        (`qbot.mcp`): `source()` is asked on every lookup, so a change the Owner makes reaches
        the next call. A runtime tool never replaces an area's own tool of the same name, and
        must use its Proposal kind's one label."""
        self._sources.append(source)

    def _runtime(self) -> dict[str, GatewayTool[Any]]:
        found: dict[str, GatewayTool[Any]] = {}
        for source in self._sources:
            for tool in source():
                if tool.name in self._tools or tool.name in found:
                    continue
                if (
                    tool.proposal is not None
                    and self._labels.get(tool.proposal.id, tool.proposal.label)
                    != tool.proposal.label
                ):
                    continue
                found[tool.name] = tool
        return found

    def get(self, name: str) -> GatewayTool[Any] | None:
        found = self._tools.get(name)
        if found is None and self._sources:
            found = self._runtime().get(name)
        return found

    def all(self) -> list[GatewayTool[Any]]:
        every = {**self._runtime(), **self._tools} if self._sources else self._tools
        return [every[name] for name in sorted(every)]

    def steps(self) -> dict[str, str]:
        """Each tool's step words, by name, for the Owner's progress line."""
        return {tool.name: tool.step for tool in self.all()}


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
