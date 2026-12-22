"""Scripted models for Schedules and Watches qbot proposes (qbot#52), in tests and the e2e app.

- "Propose: schedule every day at 9 summarise my mail" calls `propose_schedule` with those words
  ("schedule …") or `propose_watch` ("watch …"); several, in one step, split by " || ". Once the
  Owner decides it answers "Approved: …" or "Rejected: …" (`ProposingChatModel`).
- "After reading a page, propose: …" first reads a web page (`support.outside_area`), which marks
  the Task as having read external content, then proposes.
- "Read a page" only reads one (and is marked external).
- Anything else is answered "Done: <text>".
"""

from collections.abc import Callable
from typing import Any

from langchain_core.language_models import BaseChatModel

from qbot.agent.fake_model import scripted
from qbot.agent.protocol import TaskRequest
from qbot.gateway.tools import ToolRegistry, discover_tools
from support import outside_area
from support.outside_area.outside_page.gateway_tools import read_call
from support.proposing_model import ProposingChatModel

PROPOSE = "Propose:"
READ = "Read a page"
AFTER_READING = "After reading a page, propose:"


def rule_tools() -> ToolRegistry:
    """qbot's own gateway tools, and one that reads a web page."""
    return ToolRegistry([*discover_tools().all(), *discover_tools(outside_area).all()])


def proposal_calls(text: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for number, part in enumerate(text.split(" || "), start=1):
        words = part.strip()
        tool = "propose_watch" if words.lower().startswith("watch") else "propose_schedule"
        calls.append({"name": tool, "args": {"words": words}, "id": f"propose-{number}"})
    return calls


def rule_script(request: TaskRequest) -> BaseChatModel | None:
    """The model for a proposing request, or None for any other."""
    if request.text.startswith(AFTER_READING):
        calls = proposal_calls(request.text.removeprefix(AFTER_READING))
        return ProposingChatModel(calls=calls, before=[read_call()])
    if request.text.startswith(READ):
        return ProposingChatModel(calls=[read_call()])
    if request.text.startswith(PROPOSE):
        return ProposingChatModel(calls=proposal_calls(request.text.removeprefix(PROPOSE)))
    return None


def rule_model() -> Callable[[TaskRequest], BaseChatModel]:
    def model(request: TaskRequest) -> BaseChatModel:
        return rule_script(request) or scripted(f"Done: {request.text}")

    return model
