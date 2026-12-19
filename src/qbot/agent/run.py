"""One Task, run by deepagents (ADR-0003): the loop, the Plan, summarisation, Anthropic prompt
caching and StateBackend scratch space, with a checkpointer that saves through the gateway.

`run_task` is the same in the container and in-process; only the model and the gateway's
transport differ. It reports through `emit`: a step per tool call, the Plan whenever it changes,
then the answer, or why it failed.

**Resuming** (`TaskRequest.resume`, qbot#6): when the agent stopped under a Task, the app runs it
once more and the graph carries on from the thread's last checkpoint, re-running the step that was
under way from its start (so qbot's tools must be safe to run twice). If the thread has nothing
pending (the Task never got going), the question is asked afresh.

If the gateway can't be reached at all, the agent stops without a `failed` event, as a killed
container does, so the app resumes the Task rather than failing it.
"""

from collections.abc import Awaitable, Callable
from typing import Any, cast

import httpx
from deepagents import create_deep_agent  # pyright: ignore[reportUnknownVariableType]
from deepagents.backends import StateBackend
from langchain.agents.middleware import TodoListMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage

from qbot.agent.checkpointer import GatewayCheckpointSaver
from qbot.agent.gateway_client import GatewayClient
from qbot.agent.protocol import (
    AgentEvent,
    AnswerEvent,
    FailedEvent,
    PlanEvent,
    PlanItem,
    StepEvent,
    TaskRequest,
)
from qbot.agent.tools import gateway_tools

Emit = Callable[[AgentEvent], Awaitable[None]]

# How many graph steps one Task may take before LangGraph stops it.
RECURSION_LIMIT = 100


def answer_text(message: AIMessage) -> str:
    """The text of the model's last message: its text blocks, joined."""
    content: Any = message.content
    if isinstance(content, str):
        return content.strip()
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":  # pyright: ignore[reportUnknownMemberType]
            parts.append(str(block.get("text", "")))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    return "".join(parts).strip()


def fit_context(model: BaseChatModel, context_tokens: int | None) -> None:
    """Tells deepagents the model's context, as the app counts it (`TaskRequest.context_tokens`).
    Its summarisation then works from it: once a call would pass 85% of it, the older turns of
    the Conversation are summarised, keeping the latest 10% as they were."""
    if context_tokens is not None:
        model.profile = {**(model.profile or {}), "max_input_tokens": context_tokens}


def _plan(todos: Any) -> PlanEvent | None:
    if not isinstance(todos, list):
        return None
    items: list[PlanItem] = []
    for todo in todos:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(todo, dict):
            items.append(
                PlanItem(
                    text=str(todo.get("content", "")),  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                    status=str(todo.get("status", "")),  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                )
            )
    return PlanEvent(items=items)


async def run_task(
    request: TaskRequest, *, gateway: GatewayClient, model: BaseChatModel, emit: Emit
) -> None:
    try:
        fit_context(model, request.context_tokens)
        agent = create_deep_agent(
            model=model,
            tools=await gateway_tools(gateway),
            system_prompt=request.system_prompt,
            middleware=[TodoListMiddleware()],
            backend=StateBackend(),
            checkpointer=GatewayCheckpointSaver(gateway),
        )
        last: AIMessage | None = None
        config: Any = {
            "configurable": {"thread_id": request.thread_id},
            "recursion_limit": RECURSION_LIMIT,
        }
        question: Any = {"messages": [{"role": "user", "content": request.text}]}
        # The last checkpoint still has tasks to run (or whose writes to apply): carry on from it.
        if request.resume and (await agent.aget_state(config)).tasks:  # pyright: ignore[reportUnknownMemberType]
            question = None
        stream = agent.astream(  # pyright: ignore[reportUnknownMemberType]
            question, config=config, stream_mode="updates"
        )
        async for chunk in stream:
            updates: list[Any] = list(chunk.values())  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            for update in updates:
                if not isinstance(update, dict):
                    continue
                update = cast(dict[str, Any], update)
                messages = cast(list[BaseMessage], update.get("messages") or [])
                for message in messages:
                    if isinstance(message, AIMessage):
                        last = message
                        for call in message.tool_calls:
                            await emit(StepEvent(tool=call["name"]))
                if "todos" in update:
                    plan = _plan(update["todos"])
                    if plan is not None:
                        await emit(plan)
        text = answer_text(last) if last is not None else ""
        if text == "":
            await emit(FailedEvent(reason="qbot's model gave no answer."))
            return
        await emit(AnswerEvent(text=text))
    except httpx.TransportError:
        raise  # The way out is gone: stop, as a dead container does, and the app resumes it.
    except Exception as error:
        await emit(FailedEvent(reason=f"qbot's agent failed: {type(error).__name__}: {error}"))
