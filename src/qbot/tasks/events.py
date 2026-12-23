"""What the agent reports, read as untrusted (ADR-0001): each stdout line is checked against the
protocol's models and capped before the app keeps any of it. Ported from software-factory #265
(assistant-task-progress.ts): one line of text per step or Plan item, cut to 80 characters.
"""

import re

from pydantic import TypeAdapter, ValidationError

from qbot.agent.protocol import AgentEvent

STEP_LIMIT = 80
STEPS_KEPT = 20
PLAN_LIMIT = 30
ANSWER_LIMIT = 100_000
REASON_LIMIT = 300
MAX_LINE_BYTES = 1024 * 1024
PLAN_STATUSES = frozenset({"pending", "in_progress", "completed"})
TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

_EVENT: TypeAdapter[AgentEvent] = TypeAdapter(AgentEvent)
_SPACE = re.compile(r"[\s\x00-\x1f\x7f\u2028\u2029]+")

# The words for the deepagents tools; qbot's own tools bring theirs (GatewayTool.step).
BUILT_IN_STEPS = {
    "write_todos": "Updating its Plan",
    "task": "Handing part of it to a Subagent",
    "ls": "Using its scratch space",
    "read_file": "Using its scratch space",
    "write_file": "Using its scratch space",
    "edit_file": "Using its scratch space",
    "delete": "Using its scratch space",
    "glob": "Using its scratch space",
    "grep": "Using its scratch space",
    "read_skill": "Reading a Skill",
    "tool_search": "Looking for a tool",
}
UNKNOWN_STEP = "Using a tool"


def one_line(value: str, limit: int) -> str:
    """`value` as one line of text, cut to `limit` characters with an ellipsis."""
    line = _SPACE.sub(" ", value).strip()
    return line if len(line) <= limit else line[: limit - 1] + "…"


def parse_event(line: str | bytes) -> AgentEvent | None:
    """One line the agent wrote, if it is a well-formed event; None otherwise."""
    if len(line) > MAX_LINE_BYTES:
        return None
    try:
        return _EVENT.validate_json(line)
    except ValidationError:
        return None


def step_words(tool: str, tool_steps: dict[str, str]) -> str:
    if not TOOL_NAME.match(tool):
        return UNKNOWN_STEP
    return tool_steps.get(tool) or BUILT_IN_STEPS.get(tool) or UNKNOWN_STEP


def plan_items(items: list[tuple[str, str]]) -> list[dict[str, str]]:
    """The Plan's items, each one line with a known status, at most PLAN_LIMIT."""
    kept: list[dict[str, str]] = []
    for text, status in items:
        line = one_line(text, STEP_LIMIT)
        if line and status in PLAN_STATUSES:
            kept.append({"text": line, "status": status})
    return kept[:PLAN_LIMIT]


def answer_text(text: str) -> str:
    text = text.replace("\x00", "").strip()
    return text if len(text) <= ANSWER_LIMIT else text[:ANSWER_LIMIT] + "\n\n…"
