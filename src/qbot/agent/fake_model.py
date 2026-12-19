"""The scripted chat model the agent runs on in tests and `make dev`: LangChain's
`GenericFakeChatModel`, which plays back the messages it is given, one per model call.

`demo_script` is what the e2e tests and `make dev` ask: it makes a Plan, ticks it, and answers in
Markdown, so the Chat page has progress to show.
"""

import asyncio
from collections.abc import Callable, Sequence
from typing import Any, override

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatResult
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
    return scripted(
        plan_call("plan-1", ("Read the question", "in_progress"), ("Write the answer", "pending")),
        plan_call(
            "plan-2", ("Read the question", "completed"), ("Write the answer", "in_progress")
        ),
        AIMessage(
            content=(
                "## A scripted answer\n\n"
                f"You asked: *{question.strip()[:200]}*\n\n"
                "- This is the **fake model** of tests and `make dev`.\n"
                "- A real Task runs on Claude, in the agent's container."
            )
        ),
        delay=delay,
    )


def demo_model(delay: float = 0.0) -> Callable[[TaskRequest], BaseChatModel]:
    """A fresh demo script for each Task, on its question."""

    def model(request: TaskRequest) -> BaseChatModel:
        return demo_script(request.text, delay=delay)

    return model
