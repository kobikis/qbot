"""The scripted chat model the agent runs on in tests and `make dev`: LangChain's
`GenericFakeChatModel`, which plays back the messages it is given, one per model call.

`demo_script` is what the e2e tests and `make dev` ask: it makes a Plan, ticks it, and answers in
Markdown, so the Chat page has progress to show. In a Conversation's follow-up, its answer also
says which earlier turns reached it.
"""

import asyncio
from collections.abc import Callable, Sequence
from typing import Any, override

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

from qbot.agent.protocol import TaskRequest


class ScriptedChatModel(GenericFakeChatModel):
    """Plays back `messages`, waiting `delay` seconds before each, and takes any tools."""

    delay: float = 0.0

    @override
    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> Runnable[Any, AIMessage]:
        return self

    @override
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self.delay > 0:
            await asyncio.sleep(self.delay)
        return self._generate(messages, stop=stop, **kwargs)


class DemoChatModel(ScriptedChatModel):
    """The scripted model, whose answer (its turn without tool calls) ends by naming the earlier
    turns of the Conversation it was sent, the first one quoted."""

    @override
    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        result = await super()._agenerate(messages, stop, run_manager, **kwargs)
        message = result.generations[0].message
        earlier = [m.text for m in messages if isinstance(m, HumanMessage)][:-1]
        if not earlier or not isinstance(message, AIMessage) or message.tool_calls:
            return result
        first = " ".join(earlier[0].split())[:80]
        turns = "1 turn" if len(earlier) == 1 else f"{len(earlier)} turns"
        note = f"\n\nEarlier in this conversation ({turns}): *{first}*"
        answer = AIMessage(content=f"{message.text}{note}", id=message.id)
        return ChatResult(generations=[ChatGeneration(message=answer)])


def scripted(*messages: AIMessage | str, delay: float = 0.0) -> ScriptedChatModel:
    return ScriptedChatModel(messages=iter(messages), delay=delay)


def plan_call(call_id: str, *steps: tuple[str, str]) -> AIMessage:
    """A model turn that writes the Plan: (step, status) pairs."""
    todos = [{"content": text, "status": status} for text, status in steps]
    return AIMessage(
        content="",
        tool_calls=[{"name": "write_todos", "args": {"todos": todos}, "id": call_id}],
    )


def demo_script(question: str, *, delay: float = 0.0) -> ScriptedChatModel:
    return DemoChatModel(
        messages=iter(
            [
                plan_call(
                    "plan-1", ("Read the question", "in_progress"), ("Write the answer", "pending")
                ),
                plan_call(
                    "plan-2",
                    ("Read the question", "completed"),
                    ("Write the answer", "in_progress"),
                ),
                AIMessage(
                    content=(
                        "## A scripted answer\n\n"
                        f"You asked: *{question.strip()[:200]}*\n\n"
                        "- This is the **fake model** of tests and `make dev`.\n"
                        "- A real Task runs on Claude, in the agent's container."
                    )
                ),
            ]
        ),
        delay=delay,
    )


def demo_model(delay: float = 0.0) -> Callable[[TaskRequest], BaseChatModel]:
    """A fresh demo script for each Task, on its question."""

    def model(request: TaskRequest) -> BaseChatModel:
        return demo_script(request.text, delay=delay)

    return model
