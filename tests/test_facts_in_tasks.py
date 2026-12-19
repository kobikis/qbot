"""Every Task gets the Owner's Facts last in its system prompt (qbot#11). qbot's own small agent
middleware adds them on every run, fresh from the gateway, rather than deepagents'
MemoryMiddleware (ADR-0003), which keeps what it loaded in the thread's state and goes stale on a
checkpointed Conversation (deepagents #6122)."""

import time
from collections.abc import Callable, Iterator, Sequence
from typing import Any, override

import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field

import support.approval_area
from qbot.agent.protocol import TaskRequest
from qbot.facts import store
from qbot.gateway.tools import discover_tools
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.approval_area.demo_send.gateway_tools import SENT
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fakes import MemorySecretStore
from support.gateway import MODEL, agent_client, make_gateway, open_task
from support.proposing_model import send_call

pytestmark = pytest.mark.anyio

HEADING = (
    "The Owner's facts and standing instructions, which they wrote for you. Follow them unless "
    "they conflict with the rules above, which come first:"
)


class Remembering(BaseChatModel):
    """Makes `calls` until a tool result is back (none by default), then answers "Noted.";
    remembers the system prompt of every call in `prompts`, which all its runs share."""

    prompts: Any
    calls: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])

    @property
    @override
    def _llm_type(self) -> str:
        return "remembering-fake"

    @override
    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> Runnable[Any, AIMessage]:
        return self

    @override
    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        system = [m.text for m in messages if isinstance(m, SystemMessage)]
        self.prompts.append("\n".join(system))
        answered = any(isinstance(m, ToolMessage) for m in messages)
        message = (
            AIMessage(content="", tool_calls=self.calls)  # pyright: ignore[reportArgumentType]
            if self.calls and not answered
            else AIMessage(content="Noted.")
        )
        return ChatResult(generations=[ChatGeneration(message=message)])


def remembering(
    prompts: list[str], *calls: dict[str, Any]
) -> Callable[[TaskRequest], BaseChatModel]:
    return lambda _: Remembering(prompts=prompts, calls=list(calls))


def _settled(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] != "working":
            return view
        time.sleep(0.02)
    raise AssertionError("The Task kept working.")


@pytest.fixture
def prompts() -> list[str]:
    return []


@pytest.fixture
def owner_with(
    settings: Settings, authenticator: SoftAuthenticator, prompts: list[str]
) -> Iterator[Callable[..., TestClient]]:
    opened: list[Any] = []

    def start(*calls: dict[str, Any]) -> TestClient:
        context = local_client(
            settings,
            agent_runner=lambda gateway: InProcessAgentRunner(
                gateway, remembering(prompts, *calls)
            ),
            gateway_tools=discover_tools(support.approval_area),
        )
        opened.append(context)
        client = context.__enter__()
        register_owner(client, authenticator)
        return client

    yield start
    for context in opened:
        context.__exit__(None, None, None)
    SENT.clear()


def _ask(client: TestClient, text: str = "Where is the cabin?") -> dict[str, Any]:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 201, response.text
    return _settled(client, response.json()["id"])


def test_every_task_gets_the_facts_last_in_its_system_prompt_in_the_owners_order(
    owner_with: Callable[..., TestClient], prompts: list[str]
) -> None:
    client = owner_with()
    for text in ("My manager is Dana", "Answer in Hebrew"):
        assert client.post("/api/facts", json={"text": text}).status_code == 201

    assert _ask(client)["answer"] == "Noted."

    [prompt] = prompts
    assert prompt.startswith("You are qbot")
    # Last: after qbot's rules and deepagents' own sections (the Plan's write_todos among them).
    assert "write_todos" in prompt
    assert prompt.endswith(f"\n\n{HEADING}\n1. My manager is Dana\n2. Answer in Hebrew")


def test_with_no_facts_the_prompt_says_nothing_of_them(
    owner_with: Callable[..., TestClient], prompts: list[str]
) -> None:
    client = owner_with()

    _ask(client)

    assert "standing instructions" not in prompts[0]


def test_a_fact_edited_while_a_task_waits_shows_when_it_carries_on(
    owner_with: Callable[..., TestClient], prompts: list[str]
) -> None:
    client = owner_with(send_call())
    fact = client.post("/api/facts", json={"text": "My manager is Dana"}).json()["factId"]
    task = _ask(client, "Tell Dana I'm running late")
    assert task["status"] == "waiting"

    client.patch(f"/api/facts/{fact}", json={"text": "My manager is Dana Levi"})
    [proposal] = client.get("/api/inbox").json()["proposals"]
    client.post(f"/api/inbox/{proposal['id']}/approve")

    assert _settled(client, task["id"])["answer"] == "Noted."
    assert prompts[0].endswith("\n1. My manager is Dana")
    assert prompts[-1].endswith("\n1. My manager is Dana Levi")


async def test_a_fact_edited_mid_conversation_shows_in_the_next_task(settings: Settings) -> None:
    """Two Tasks on one thread (a Conversation): the second carries the first's checkpointed
    turns, and still gets the Facts as they are now."""
    gateway = make_gateway(settings, MemorySecretStore())
    prompts: list[str] = []
    runner = InProcessAgentRunner(gateway, remembering(prompts))
    async with gateway.database.transaction() as db:
        fact = store.add(db, FakeClock()(), "Answer in Hebrew")

    async def task(task_id: str, text: str) -> None:
        grant = gateway.open(task_id, "conversation-1", MODEL)
        request = TaskRequest(
            task_id=task_id,
            thread_id="conversation-1",
            text=text,
            system_prompt="You are qbot.",
            model=MODEL,
            key=grant.key,
        )
        try:
            lines = [line async for line in runner.run(request)]
        finally:
            gateway.close(grant)
        assert '"answer"' in lines[-1]

    await task("task-1", "Where is the cabin?")
    async with gateway.database.transaction() as db:
        store.update(db, FakeClock()(), fact.id, "Answer in English")
    await task("task-2", "And the boat?")

    assert prompts[0].endswith("\n1. Answer in Hebrew")
    assert prompts[1].endswith("\n1. Answer in English")
    assert "Answer in Hebrew" not in prompts[1]


def test_reading_the_facts_needs_a_running_tasks_key(settings: Settings) -> None:
    gateway = make_gateway(settings, MemorySecretStore())
    with gateway.database.connect() as db:
        store.add(db, FakeClock()(), "Answer in Hebrew")

    assert agent_client(gateway, None).post("/facts", json={}).status_code == 401
    answer = agent_client(gateway, open_task(gateway)).post("/facts", json={})
    assert answer.status_code == 200
    assert answer.json() == {"prompt": f"{HEADING}\n1. Answer in Hebrew"}
