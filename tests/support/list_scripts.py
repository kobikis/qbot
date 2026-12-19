"""The e2e app's scripts for qbot and the Owner's Lists (tests/e2e_app.py):
- "add to lists: <name>: <items> | <name>: <items>" makes the fake model call add_list_items once
  for each List (items as the Owner types them: `milk, bub: 1234`), then answer "I've put those
  on your lists.";
- "change list value: <name> | <key> | <value>" makes it call change_list_value (a Proposal: it
  waits in the Inbox), then answer with what came of it ("Approved: …" or "Rejected: …")."""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import ToolCall

from qbot.agent.fake_model import scripted
from qbot.agent.protocol import TaskRequest
from qbot.lists.items import Entry, items_of
from support.proposing_model import ProposingChatModel

ADD = "add to lists:"
CHANGE = "change list value:"


def list_script(request: TaskRequest, *, delay: float = 0.0) -> BaseChatModel | None:
    text = request.text
    if text.lower().startswith(CHANGE):
        name, key, value = (part.strip() for part in text[len(CHANGE) :].split("|", 2))
        args = {"list": name, "key": key, "value": value}
        return ProposingChatModel(calls=[{"name": "change_list_value", "args": args, "id": "lv-1"}])
    if not text.lower().startswith(ADD):
        return None
    calls: list[AIMessage] = []
    for index, group in enumerate(text[len(ADD) :].split("|")):
        name, _, typed = group.partition(":")
        items = [
            {"key": item.key, "text": item.value}
            if isinstance(item, Entry)
            else {"text": item.text}
            for item in items_of(typed)
        ]
        call = ToolCall(
            name="add_list_items", args={"list": name.strip(), "items": items}, id=f"list-{index}"
        )
        calls.append(AIMessage(content="", tool_calls=[call]))
    return scripted(*calls, AIMessage(content="I've put those on your lists."), delay=delay)
