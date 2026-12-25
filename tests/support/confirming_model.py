"""A scripted model for a call an MCP server asks the Owner to confirm (qbot#121): it makes
`calls` one at a time, calls `confirm_action` whenever a result gives it an id, and answers with
the last result. Like `ProposingChatModel` it decides from this turn's messages, so it goes on
after a pause or a restart."""

import re
from typing import Any, override

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from support.proposing_model import ProposingChatModel

_ID = re.compile(r'confirm_action now with id "([0-9a-f]{32})"')


class ConfirmingChatModel(ProposingChatModel):
    # What it says before the last result, so a test sees what the model was told.
    saw: str = "Told: "

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        asked = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        turn = messages[asked + 1 :]
        results = [m for m in turn if isinstance(m, ToolMessage)]
        made = [c for m in turn if isinstance(m, AIMessage) for c in m.tool_calls]
        given = _ID.search(results[-1].text) if results else None
        left = [c for c in self.calls if c["id"] not in {m["id"] for m in made}]
        if given is not None:
            call = {
                "name": "confirm_action",
                "args": {"id": given[1]},
                "id": f"confirm-{len(made)}",
            }
            message = AIMessage(content="", tool_calls=[call])  # pyright: ignore[reportArgumentType]
        elif left:
            message = AIMessage(content="", tool_calls=[left[0]])  # pyright: ignore[reportArgumentType]
        else:
            message = AIMessage(content=f"{self.saw}{results[-1].text}")
        return ChatResult(generations=[ChatGeneration(message=message)])
