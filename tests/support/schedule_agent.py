"""A scripted model for Schedules' tests and the e2e app: it remembers each Task's request, and
tracks values on cue, as software-factory's canned Assistant did.

`track: TLV–BKK June = 612 $; BKK hotel = 80` calls `track_value` once per value, then answers.
Any other text is answered "Done: <text>".
"""

import re

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage

from qbot.agent.fake_model import ScriptedChatModel, scripted
from qbot.agent.protocol import TaskRequest

_VALUE = re.compile(r"\s*(.+?)\s*=\s*(-?\d+(?:\.\d+)?)\s*(\S*)\s*")


def track_script(text: str, *, delay: float = 0.0) -> ScriptedChatModel | None:
    """The script for `track: name = number unit; …`, or None for any other text."""
    if not text.startswith("track:"):
        return None
    calls: list[dict[str, object]] = []
    for index, part in enumerate(text.removeprefix("track:").split(";")):
        found = _VALUE.fullmatch(part)
        if found is None:
            continue
        name, number, unit = found.groups()
        value = float(number) if "." in number else int(number)
        calls.append(
            {
                "name": "track_value",
                "args": {"name": name, "unit": unit, "number": value},
                "id": f"track-{index}",
            }
        )
    return scripted(
        AIMessage(content="", tool_calls=calls),
        AIMessage(content="Looked the values up."),
        delay=delay,
    )


class RecordingModel:
    """A model factory that remembers each request and plays the script its text picks."""

    def __init__(self) -> None:
        self.requests: list[TaskRequest] = []

    def __call__(self, request: TaskRequest) -> BaseChatModel:
        self.requests.append(request)
        script = track_script(request.text)
        return script or scripted(AIMessage(content=f"Done: {request.text}"))
