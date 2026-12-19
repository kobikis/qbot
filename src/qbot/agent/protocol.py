"""What crosses between the app and the agent (ADR-0001), in both directions.

- **Into the agent, once, on stdin:** one `TaskRequest` as a JSON line. It holds the Task's key for
  the gateway, which is never in the container's env, arguments or files.
- **Out of the agent, on stdout:** `AgentEvent`s as JSON lines. The app reads them as untrusted:
  it checks each against these models and caps what it keeps (`qbot.tasks.events`).
- **Everything else** goes over HTTP to the gateway at `GATEWAY_URL`, carrying the key.

This module is in the agent's image: it imports nothing from the app.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# The agent always reaches the gateway by this name. In Docker it is the relay's alias on the
# agent's internal network; in-process, the same name is served without a socket.
GATEWAY_HOST = "qbot-gateway"
GATEWAY_CONTAINER_PORT = 8080
GATEWAY_URL = f"http://{GATEWAY_HOST}:{GATEWAY_CONTAINER_PORT}"
# Where the agent's Anthropic client points (its ANTHROPIC_BASE_URL): the gateway adds the key.
ANTHROPIC_PATH = "/anthropic"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelChoice(_Strict):
    """Which model the Task runs on. The gateway forwards calls for this model only."""

    provider: Literal["anthropic"]
    name: str


class MessageFile(_Strict):
    """A file the Owner attached to this Task's message. An image comes with its bytes, for the
    model to see on this Task's calls only; audio and video come by name only."""

    name: str
    kind: Literal["image", "audio", "video"]
    mime_type: str
    base64: str | None = Field(default=None, repr=False)


class TaskRequest(_Strict):
    """One Task, as the agent receives it on stdin. `resume` is set when the agent ran this Task
    before and stopped under it: it carries on from the thread's last checkpoint instead of
    asking `text` again."""

    task_id: str
    thread_id: str
    text: str
    system_prompt: str
    model: ModelChoice
    key: str = Field(repr=False)
    resume: bool = False
    files: list[MessageFile] = Field(default_factory=list[MessageFile], repr=False)


class StepEvent(_Strict):
    """The agent called a tool. Only its name crosses; the app words the step."""

    type: Literal["step"] = "step"
    tool: str


class PlanItem(_Strict):
    text: str
    status: str


class PlanEvent(_Strict):
    """The agent's Plan as it now stands (deepagents' `write_todos`)."""

    type: Literal["plan"] = "plan"
    items: list[PlanItem]


class AnswerEvent(_Strict):
    """The Task's answer, as Markdown. The last event of a Task that worked."""

    type: Literal["answer"] = "answer"
    text: str


class FailedEvent(_Strict):
    """The Task couldn't finish. The last event of a Task that didn't work."""

    type: Literal["failed"] = "failed"
    reason: str


AgentEvent = Annotated[
    StepEvent | PlanEvent | AnswerEvent | FailedEvent, Field(discriminator="type")
]
