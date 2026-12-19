"""Fake models for Facts in the e2e app (web/e2e/facts.spec.ts).

- "Propose a fact: <words>" calls `propose_fact` with the words; once the Owner decides it answers
  "Approved: …" or "Rejected: …" (`ProposingChatModel`).
- "Show my facts" answers with the end of its system prompt from the Owner's facts on, so the test
  sees exactly what the model was given.
"""

from collections.abc import Sequence
from typing import Any, override

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

from qbot.agent.protocol import TaskRequest
from support.proposing_model import ProposingChatModel

PROPOSE = "Propose a fact:"
SHOW = "Show my facts"
FACTS_FROM = "The Owner's facts"


class FactsEcho(BaseChatModel):
    @property
    @override
    def _llm_type(self) -> str:
        return "facts-echo"

    @override
    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> Runnable[Any, AIMessage]:
        return self

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        system = "\n".join(m.text for m in messages if isinstance(m, SystemMessage))
        at = system.find(FACTS_FROM)
        text = system[at:] if at >= 0 else "I was given no facts."
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])


def fact_script(request: TaskRequest, *, delay: float = 0.0) -> BaseChatModel | None:
    """A model for a Facts question, or None for any other (the shape of e2e_app's scripts)."""
    if request.text.startswith(PROPOSE):
        words = request.text.removeprefix(PROPOSE).strip()[:300] or "Answer in Hebrew"
        call = {"name": "propose_fact", "args": {"text": words}, "id": "fact-1"}
        return ProposingChatModel(calls=[call])
    if request.text.startswith(SHOW):
        return FactsEcho()
    return None
