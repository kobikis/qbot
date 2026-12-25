"""A scripted model for Questions (qbot#116), in tests and the e2e app.

"Ask me: Which hotel? | Sea View | Old Town" calls `ask_owner` with that question and those
suggested answers, then answers "Approved: The Owner answered: …" or "Rejected: …". "After reading
a page, ask me: …" reads a web page first, which marks the Task as having read external content.
"""

from collections.abc import Callable
from typing import Any

from langchain_core.language_models import BaseChatModel

from qbot.agent.fake_model import scripted
from qbot.agent.protocol import TaskRequest
from support.outside_area.outside_page.gateway_tools import read_call
from support.proposing_model import ProposingChatModel

ASK = "Ask me:"
AFTER_READING = "After reading a page, ask me:"


def ask_call(question: str, *choices: str, call_id: str = "ask-1") -> dict[str, Any]:
    args = {"question": question, "choices": list(choices)}
    return {"name": "ask_owner", "args": args, "id": call_id}


def _asking(text: str) -> dict[str, Any]:
    question, *choices = [part.strip() for part in text.split(" | ")]
    return ask_call(question, *choices)


def question_script(request: TaskRequest) -> BaseChatModel | None:
    """The model for a request that asks the Owner something, or None for any other."""
    if request.text.startswith(AFTER_READING):
        call = _asking(request.text.removeprefix(AFTER_READING))
        return ProposingChatModel(calls=[call], before=[read_call()])
    if request.text.startswith(ASK):
        return ProposingChatModel(calls=[_asking(request.text.removeprefix(ASK))])
    return None


def question_model() -> Callable[[TaskRequest], BaseChatModel]:
    def model(request: TaskRequest) -> BaseChatModel:
        return question_script(request) or scripted(f"Done: {request.text}")

    return model
