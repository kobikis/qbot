"""A fake model for Save as skill (qbot#15), for the tests and the e2e app.

A drafting Task (its system prompt starts the drafting words) calls `propose_skill` with a
SKILL.md made from the request it was given; once the tool's result is back (the Owner decided,
or the app refused the draft) it answers "Approved: …" or "Rejected: …". It decides from the
conversation, so it behaves the same when the paused thread resumes in a new run. Any other Task
gets `other`'s model.
"""

import json
import re
from collections.abc import Callable

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage

from qbot.agent.fake_model import scripted
from qbot.agent.protocol import TaskRequest
from qbot.skills.drafts import NAME_LIMIT
from support.proposing_model import ProposingChatModel

DRAFTING = "Draft a Skill (a SKILL.md)"
_REQUEST = re.compile(r"^Request: (\".*\")$", re.MULTILINE)
_NAME = re.compile(r"^Name it exactly: (\S+)$", re.MULTILINE)


def drafted_skill(request: str, name: str | None = None) -> str:
    """The SKILL.md the fake model drafts for `request`."""
    if name is None:
        words = re.sub(r"[^a-z0-9]+", "-", request.lower()).strip("-")
        name = "-".join(words.split("-")[:4])[:NAME_LIMIT].strip("-") or "saved-request"
    return "\n".join(
        [
            "---",
            f"name: {name}",
            f"description: When the Owner asks: {request[:200]}",
            "---",
            f"# {name}",
            "",
            f"When the Owner asks: {request}",
            "",
            "Answer the same way as last time, briefly.",
        ]
    )


def propose_call(skill: str, call_id: str = "skill-1") -> dict[str, object]:
    return {"name": "propose_skill", "args": {"skill": skill}, "id": call_id}


def drafting_model(request: TaskRequest, *, skill: str | None = None) -> BaseChatModel | None:
    """The drafting model for a drafting Task (proposing `skill`, else a draft of its request);
    None for any other Task."""
    if DRAFTING not in request.system_prompt:
        return None
    if skill is None:
        found = _REQUEST.search(request.system_prompt)
        asked = json.loads(found.group(1)) if found else "the request"
        name = _NAME.search(request.system_prompt)
        skill = drafted_skill(asked, name.group(1) if name else None)
    return ProposingChatModel(calls=[propose_call(skill)])


def drafting_or(
    other: Callable[[TaskRequest], BaseChatModel],
) -> Callable[[TaskRequest], BaseChatModel]:
    """A model factory: the drafting model for a drafting Task, `other`'s for the rest."""

    def model(request: TaskRequest) -> BaseChatModel:
        return drafting_model(request) or other(request)

    return model


def answers(request: TaskRequest) -> BaseChatModel:
    """A model that answers any Task "Answer to <its text>"."""
    return scripted(AIMessage(content=f"Answer to {request.text}"))
