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
# Where the agent's Ollama client points: the gateway forwards to Ollama on the Mac.
OLLAMA_PATH = "/ollama"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelChoice(_Strict):
    """Which model the Task runs on, or its Subagents (`TaskRequest.subagent_model`). The gateway
    forwards calls for these only.

    On Ollama, `context_tokens` is the model's context size as the app found it (its `num_ctx`):
    deepagents can't learn it from Ollama, and summarises from it.

    On Claude, `effort` is how much the model thinks and writes. Missing, it is the model's own
    default."""

    provider: Literal["anthropic", "ollama"]
    name: str
    context_tokens: Annotated[int, Field(ge=1024, le=1_048_576)] | None = None
    effort: Literal["low", "medium", "high"] | None = None


class MessageFile(_Strict):
    """A file the Owner attached to this Task's message. An image comes with its bytes, for the
    model to see on this Task's calls only; audio and video come by name only."""

    name: str
    kind: Literal["image", "audio", "video"]
    mime_type: str
    base64: str | None = Field(default=None, repr=False)


class Decision(_Strict):
    """The Owner's answer to one paused tool call (deepagents' HITL decision). A reject carries
    the words the model gets in place of the tool's result."""

    type: Literal["approve", "reject"]
    message: str | None = None


class TaskRequest(_Strict):
    """One Task, as the agent receives it on stdin.

    `resume` is set when the agent ran this Task before and stopped under it: it carries on from
    the thread's last checkpoint instead of asking `text` again. With `decisions`, the Task's
    thread is paused for the Owner (a `paused` event) and this run continues it: for each
    interrupt id, the decisions on its tool calls, in their order.
    """

    task_id: str
    thread_id: str
    text: str
    system_prompt: str
    model: ModelChoice
    # What the Task's Subagents run on (ADR-0006). Missing, they run on `model`.
    subagent_model: ModelChoice | None = None
    key: str = Field(repr=False)
    decisions: dict[str, list[Decision]] | None = None
    resume: bool = False
    files: list[MessageFile] = Field(default_factory=list[MessageFile], repr=False)
    # Whether an earlier Task of the Conversation read something private (ADR-0004): the
    # Task starts as having read it.
    read_private: bool = False
    # The model's context, in tokens, as deepagents' summarisation should count it. Missing,
    # the model's own profile (or deepagents' fallback) decides.
    context_tokens: Annotated[int, Field(ge=1_000, le=10_000_000)] | None = None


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


class PausedAction(_Strict):
    """A tool call waiting for the Owner, as the model made it."""

    tool: str
    arguments: dict[str, object]


class PausedInterrupt(_Strict):
    id: str
    actions: list[PausedAction]


class PausedEvent(_Strict):
    """The run stopped before tool calls marked for approval (`interrupt_on`). The last event of
    a run that paused; the app resumes the thread once the Owner decides
    (`TaskRequest.decisions`)."""

    type: Literal["paused"] = "paused"
    interrupts: list[PausedInterrupt]


AgentEvent = Annotated[
    StepEvent | PlanEvent | AnswerEvent | FailedEvent | PausedEvent, Field(discriminator="type")
]
