"""The e2e app's script for qbot adding to-dos (tests/e2e_app.py): a question
"action items: <text> [due YYYY-MM-DD] | <text> …" makes the fake model call add_todo once for
each in turn, then answer "Here are your action items."."""

import re

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import ToolCall

from qbot.agent.fake_model import scripted
from qbot.agent.protocol import TaskRequest

PREFIX = "action items:"


def todo_script(request: TaskRequest, *, delay: float = 0.0) -> BaseChatModel | None:
    if not request.text.lower().startswith(PREFIX):
        return None
    calls: list[AIMessage] = []
    for index, item in enumerate(request.text[len(PREFIX) :].split("|")):
        dated = re.fullmatch(r"\s*(.*?)\s+due\s+(\d{4}-\d{2}-\d{2})\s*", item)
        args = {"text": dated[1], "due": dated[2]} if dated else {"text": item.strip()}
        call = ToolCall(name="add_todo", args=args, id=f"todo-{index}")
        calls.append(AIMessage(content="", tool_calls=[call]))
    return scripted(
        *calls,
        AIMessage(content="Here are your action items."),
        delay=delay,
    )
