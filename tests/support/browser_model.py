"""A fake model that uses the Browser: asked "browse: <url> | <step> | <step>…", it calls
`open_page` for the url, then each step in turn ("fill 3 Haifa", "select 6 3", "click 7",
"read", "read 15000"), then answers "From the Browser:" and what the last call gave it (or the
words it was refused in). So a test (and the e2e app) can drive the Browser with no real model."""

import re
from collections.abc import Callable
from typing import Any, override

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from qbot.agent.protocol import TaskRequest

CUE = re.compile(r"^browse:\s*(.+)$", re.IGNORECASE | re.DOTALL)
ANSWER = "From the Browser:"


def _text(content: Any) -> str:
    blocks = [content] if isinstance(content, str) else list(content)
    return "\n".join(b if isinstance(b, str) else str(b.get("text", "")) for b in blocks)


def calls_of(text: str) -> list[tuple[str, dict[str, Any]]]:
    """The tool calls "browse: …" asks for, in order."""
    match = CUE.match(text.strip())
    if match is None:
        return []
    url, *steps = (part.strip() for part in match.group(1).split("|"))
    calls: list[tuple[str, dict[str, Any]]] = [("open_page", {"url": url})]
    for step in steps:
        word, _, rest = step.partition(" ")
        number, _, words = rest.strip().partition(" ")
        match word:
            case "fill":
                calls.append(("fill", {"n": int(number), "text": words}))
            case "select":
                calls.append(("select", {"n": int(number), "option": words}))
            case "click":
                calls.append(("click", {"n": int(number)}))
            case "open":
                calls.append(("open_page", {"url": rest.strip()}))
            case "read":
                calls.append(("read_page", {"offset": int(number)} if number else {}))
            case _:
                raise ValueError(f"Not a Browser step: {step}")
    return calls


class BrowsingModel(BaseChatModel):
    @override
    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    @property
    @override
    def _llm_type(self) -> str:
        return "browsing-fake"

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        # Only what came after the Owner's last message: a Conversation holds earlier turns.
        last = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        results = [m for m in messages[last:] if isinstance(m, ToolMessage)]
        calls = calls_of(str(messages[last].text))
        if len(results) < len(calls):
            name, args = calls[len(results)]
            reply = AIMessage(
                content="", tool_calls=[{"name": name, "args": args, "id": f"b-{len(results)}"}]
            )
        else:
            said = _text(results[-1].content) if results else ""
            reply = AIMessage(content=f"{ANSWER}\n\n{said}")
        return ChatResult(generations=[ChatGeneration(message=reply)])


def browsing_or(
    other: Callable[[TaskRequest], BaseChatModel],
) -> Callable[[TaskRequest], BaseChatModel]:
    """The browsing model for a "browse: …" request, `other` for anything else."""

    def model(request: TaskRequest) -> BaseChatModel:
        return BrowsingModel() if CUE.match(request.text.strip()) else other(request)

    return model
