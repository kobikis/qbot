"""When the agent is down (decision Q25b): a Task in flight resumes once from its last checkpoint,
new Tasks queue with the "restarting" reply while it can't run, and the queue runs in order once
it is back. The agent is the real one, in-process on a scripted model, killed mid-Task by the
test (`support.agents.DyingAgent`); Docker is never run."""

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Callable, Generator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from qbot.agent.fake_model import plan_call, scripted
from qbot.agent.gateway_client import GatewayClient
from qbot.agent.protocol import AgentEvent, TaskRequest
from qbot.agent.run import run_task
from qbot.container.docker import DOCKER_NOT_RUNNING
from qbot.db import Database
from qbot.gateway import Gateway
from qbot.gateway.tools import GatewayTool, ToolContext, ToolInput, ToolRegistry, ToolResult
from qbot.settings import Settings
from qbot.tasks.runner import AgentUnavailable
from qbot.tasks.service import STOPPED_TWICE, WAITING
from support.agents import DyingAgent, Script
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner, sign_in
from support.fake_ollama import FakeOllama
from support.gateway import MODEL

QUESTION = "Plan my Lisbon trip"
FAST_RETRY = 0.02


def _script(*, die_at: tuple[int, ...] = ()) -> Script:
    return Script(
        plan_call("p1", ("Look at flights", "in_progress"), ("Book a hotel", "pending")),
        plan_call("p2", ("Look at flights", "completed"), ("Book a hotel", "in_progress")),
        "Fly Tuesday, stay in Alfama.",
        die_at=die_at,
    )


@contextmanager
def _qbot(
    settings: Settings,
    authenticator: SoftAuthenticator,
    script: Script,
    *,
    register: bool = True,
    gateway_tools: ToolRegistry | None = None,
) -> Generator[tuple[TestClient, DyingAgent]]:
    made: list[DyingAgent] = []

    def runner(gateway: Gateway) -> DyingAgent:
        made.append(DyingAgent(gateway, script))
        return made[0]

    with local_client(settings, agent_runner=runner, gateway_tools=gateway_tools) as client:
        _app(client).state.tasks.agent.retry_every = FAST_RETRY
        if register:
            register_owner(client, authenticator)
        else:
            sign_in(client, authenticator)
        yield client, made[0]


def _app(client: TestClient) -> FastAPI:
    app = client.app
    assert isinstance(app, FastAPI)
    return app


def _ask(client: TestClient, text: str = QUESTION) -> dict[str, Any]:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 201, response.text
    return response.json()


def _until(
    client: TestClient, task_id: str, done: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    view: dict[str, Any] = {}
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if done(view):
            return view
        time.sleep(0.01)
    raise AssertionError(f"The Task never got there: {view}")


def _ended(client: TestClient, task_id: str) -> dict[str, Any]:
    return _until(client, task_id, lambda view: view["status"] in {"done", "failed"})


def _agent_status(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/agent")
    assert response.status_code == 200, response.text
    return response.json()


def test_a_task_whose_agent_dies_resumes_once_from_its_last_checkpoint(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    script = _script(die_at=(2,))
    with _qbot(settings, authenticator, script) as (client, agent):
        view = _ended(client, _ask(client)["id"])

    assert view["status"] == "done"
    assert view["answer"] == "Fly Tuesday, stay in Alfama."
    first, resumed = agent.requests
    assert (first.resume, resumed.resume) == (False, True)
    assert resumed.key != first.key
    # It carried on from its checkpoint: the model's first turn wasn't asked again, the question
    # is in its history once, and its Plan's tool call had already run.
    assert script.calls == 4
    history = script.seen[2]
    assert [m.content for m in history if isinstance(m, HumanMessage)] == [QUESTION]
    assert any(isinstance(m, ToolMessage) for m in history)
    assert [step["text"] for step in view["steps"]] == ["Updating its Plan", "Updating its Plan"]
    assert view["plan"][0] == {"text": "Look at flights", "status": "completed"}


def test_a_task_whose_agent_dies_twice_fails_saying_so(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    with _qbot(settings, authenticator, _script(die_at=(2, 3))) as (client, agent):
        view = _ended(client, _ask(client)["id"])

    assert view["status"] == "failed"
    assert view["failure"] == STOPPED_TWICE
    assert STOPPED_TWICE == "Couldn't finish: qbot's agent stopped twice. Ask again."
    assert view["answer"] is None
    assert len(agent.requests) == 2


class _Nothing(ToolInput):
    pass


def _packed(ctx: ToolContext, _: _Nothing) -> ToolResult:
    ctx.add_answer_line("Packed 1 bag.")
    return ToolResult(text="Packed.")


def _once_a_task() -> ToolRegistry:
    """A tool a Task may call once, which says so under the answer."""
    return ToolRegistry(
        [
            GatewayTool(
                name="pack",
                description="Packs the bag.",
                step="Packing the bag",
                input=_Nothing,
                run=_packed,
                max_calls_per_task=1,
            )
        ]
    )


def _pack(call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": "pack", "args": {}, "id": call_id}])


def test_a_resumed_task_keeps_its_answers_lines_and_its_count_of_tool_calls(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    script = Script(_pack("c1"), _pack("c2"), "All packed.", die_at=(2,))
    with _qbot(settings, authenticator, script, gateway_tools=_once_a_task()) as (client, agent):
        view = _ended(client, _ask(client)["id"])

    assert [request.resume for request in agent.requests] == [False, True]
    assert view["answer"] == "All packed."
    # Only the run that died packed the bag: its line is still under the answer.
    assert view["lines"] == ["Packed 1 bag."]
    # And its call still counts: the resumed run's own is one too many.
    refused = script.seen[-1][-1]
    assert isinstance(refused, ToolMessage)
    assert "pack has been called its 1 times for this Task" in str(refused.content)


def test_while_the_agent_cant_start_tasks_queue_then_run_in_order_once_its_back(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    script = Script(reply=lambda messages: f"Answered {messages[-1].content}.")
    with _qbot(settings, authenticator, script) as (client, agent):
        agent.down = DOCKER_NOT_RUNNING
        first = _ask(client, "first")
        waiting = _until(client, first["id"], lambda view: view["status"] == "queued")
        second = _ask(client, "second")
        third = _ask(client, "third")

        assert waiting["notice"] == WAITING
        assert WAITING == "qbot's agent is restarting; I'll answer as soon as it's back."
        assert (second["status"], second["notice"]) == ("queued", WAITING)
        assert _agent_status(client) == {
            "state": "down",
            "problem": DOCKER_NOT_RUNNING,
            "waiting": 3,
        }
        # Everything that needs no model keeps working.
        assert [t["text"] for t in client.get("/api/tasks").json()] == ["first", "second", "third"]
        time.sleep(FAST_RETRY * 5)
        assert client.get(f"/api/tasks/{third['id']}").json()["status"] == "queued"
        assert agent.requests == []

        agent.down = None
        views = [_ended(client, task["id"]) for task in (first, second, third)]
        status = _agent_status(client)

    assert [request.text for request in agent.requests] == ["first", "second", "third"]
    assert [view["answer"] for view in views] == [
        "Answered first.",
        "Answered second.",
        "Answered third.",
    ]
    assert all(view["notice"] is None for view in views)
    assert status == {"state": "up", "problem": None, "waiting": 0}


def test_a_task_in_flight_when_docker_stops_waits_then_resumes_before_the_queue(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    script = Script(
        plan_call("p1", ("Look at flights", "in_progress")),
        "Fly Tuesday.",
        "Queued answer.",
        die_at=(2,),
    )
    with _qbot(settings, authenticator, script) as (client, agent):
        agent.down = None
        original = agent.run

        async def run_then_docker_stops(request: Any) -> Any:
            async for line in original(request):
                yield line
            agent.down = DOCKER_NOT_RUNNING  # Docker Desktop quit, taking the container with it.

        agent.run = run_then_docker_stops  # type: ignore[method-assign]
        in_flight = _ask(client)
        _until(client, in_flight["id"], lambda view: view["status"] == "queued")
        later = _ask(client, "later")

        assert _agent_status(client)["state"] == "down"
        assert later["status"] == "queued"

        agent.down = None
        agent.run = original  # type: ignore[method-assign]
        resumed, after = _ended(client, in_flight["id"]), _ended(client, later["id"])

    assert [(r.text, r.resume) for r in agent.requests] == [
        (QUESTION, False),
        (QUESTION, True),
        ("later", False),
    ]
    # The two run side by side once it's back, so either may reach the model first.
    assert {resumed["answer"], after["answer"]} == {"Fly Tuesday.", "Queued answer."}


class FlappingAgent:
    """Down while `down` is set; each name in `fail_once` finds it gone once more, as when
    Docker quits again just as qbot starts on its queue. Otherwise it answers at once."""

    def __init__(self) -> None:
        self.down: str | None = None
        self.fail_once: set[str] = set()
        self.requests: list[str] = []
        self.resumed: list[str] = []

    async def prepare(self) -> None:
        if self.down is not None:
            raise AgentUnavailable(self.down)

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        await self.prepare()
        if request.text in self.fail_once:
            self.fail_once.discard(request.text)
            raise AgentUnavailable(DOCKER_NOT_RUNNING)
        self.requests.append(request.text)
        if request.resume:
            self.resumed.append(request.text)
        yield json.dumps({"type": "answer", "text": f"Answered {request.text}."})


class SlowShow(httpx.AsyncBaseTransport):
    """The fake Ollama, whose model details (asked as each Task's first run starts) wait while
    `hold` says so."""

    def __init__(self) -> None:
        self._inner = httpx.ASGITransport(FakeOllama().app)
        self.hold: Callable[[], bool] = lambda: False
        self.holding = False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/show":
            deadline = time.monotonic() + 5
            while self.hold() and time.monotonic() < deadline:
                self.holding = True
                await asyncio.sleep(0.01)
        return await self._inner.handle_async_request(request)


def test_an_agent_gone_again_while_the_queue_drains_is_retried_until_the_queue_runs(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    agent = FlappingAgent()
    ollama = SlowShow()
    with local_client(settings, agent_runner=lambda _: agent, ollama_transport=ollama) as client:
        tasks = _app(client).state.tasks
        tasks.agent.retry_every = FAST_RETRY
        register_owner(client, authenticator)
        chose = client.put(
            "/api/model",
            json={
                "provider": "ollama",
                "ollamaUrl": "http://127.0.0.1:11434",
                "ollamaModel": "qwen3:8b",
            },
        )
        assert chose.status_code == 200, chose.text
        agent.down = DOCKER_NOT_RUNNING
        first = _ask(client, "first")
        _until(client, first["id"], lambda view: view["status"] == "queued")
        second = _ask(client, "second")

        # Back: the queue drains, "first" finds it gone again while "second" is still starting.
        agent.fail_once = {"first"}
        ollama.hold = lambda: tasks.agent_status().state != "down"
        agent.down = None
        after = _ended(client, second["id"])
        ollama.hold = lambda: False
        before = _ended(client, first["id"])

    assert (before["answer"], after["answer"]) == ("Answered first.", "Answered second.")


def _choose_ollama(client: TestClient) -> None:
    chose = client.put(
        "/api/model",
        json={
            "provider": "ollama",
            "ollamaUrl": "http://127.0.0.1:11434",
            "ollamaModel": "qwen3:8b",
        },
    )
    assert chose.status_code == 200, chose.text


def test_tasks_still_queued_when_qbot_stops_mid_drain_arent_charged_a_stop(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    agent = FlappingAgent()
    ollama = SlowShow()
    with local_client(settings, agent_runner=lambda _: agent, ollama_transport=ollama) as client:
        _app(client).state.tasks.agent.retry_every = FAST_RETRY
        register_owner(client, authenticator)
        _choose_ollama(client)
        agent.down = DOCKER_NOT_RUNNING
        zero = _ask(client, "zero")
        _until(client, zero["id"], lambda view: view["status"] == "queued")
        _ask(client, "first")
        second = _ask(client, "second")

        # Back: the queue drains, and qbot stops while "first" is still starting.
        ollama.hold = lambda: True
        agent.down = None
        _ended(client, zero["id"])
        deadline = time.monotonic() + 5
        while not ollama.holding and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ollama.holding

    with local_client(
        settings, agent_runner=lambda _: agent, ollama_transport=SlowShow()
    ) as client:
        sign_in(client, authenticator)
        after = _ended(client, second["id"])

    # "second" never ran before qbot stopped: its first run isn't a resume.
    assert after["answer"] == "Answered second."
    assert "second" not in agent.resumed


class PlayedAgent:
    """Each run plays the next of `plays`: "hangs" (until it is cancelled), "stops" (as a killed
    container does), or an answer. Until `ready` is set it is still being prepared."""

    def __init__(self, *plays: str) -> None:
        self.plays = list(plays)
        self.ready = threading.Event()
        self.ready.set()
        self.hanging = threading.Event()

    async def prepare(self) -> None:
        while not self.ready.is_set():
            await asyncio.sleep(0.01)

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        play = self.plays.pop(0)
        if play == "hangs":
            self.hanging.set()
            await asyncio.Event().wait()
        if play != "stops":
            yield json.dumps({"type": "answer", "text": play})


def test_a_task_running_when_qbot_shuts_down_resumes_and_isnt_charged_a_stop(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    agent = PlayedAgent("hangs", "stops", "Fly Tuesday.")
    with local_client(settings, agent_runner=lambda _: agent) as client:
        register_owner(client, authenticator)
        task = _ask(client)
        assert agent.hanging.wait(5)

    with local_client(settings, agent_runner=lambda _: agent) as client:
        sign_in(client, authenticator)
        view = _ended(client, task["id"])

    # The agent stopped under it once since, which it may: qbot's own restart wasn't the first.
    assert (view["status"], view["answer"]) == ("done", "Fly Tuesday.")
    assert agent.plays == []


def test_while_qbot_starts_with_tasks_left_the_agent_is_restarting_and_new_ones_queue(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    agent = PlayedAgent("hangs", "First answer.", "Second answer.")
    with local_client(settings, agent_runner=lambda _: agent) as client:
        register_owner(client, authenticator)
        left = _ask(client, "first")
        assert agent.hanging.wait(5)

    agent.ready.clear()
    with local_client(settings, agent_runner=lambda _: agent) as client:
        sign_in(client, authenticator)
        assert _agent_status(client) == {"state": "restarting", "problem": None, "waiting": 1}
        new = _ask(client, "second")
        assert (new["status"], new["notice"]) == ("queued", WAITING)

        agent.ready.set()
        first, second = _ended(client, left["id"]), _ended(client, new["id"])

    assert (first["answer"], second["answer"]) == ("First answer.", "Second answer.")


def _leave_working(client: TestClient, task_id: str, *, stops: int) -> None:
    database: Database = _app(client).state.database
    with database.connect() as db:
        db.execute("UPDATE tasks SET status = 'working', answer = NULL WHERE id = ?", (task_id,))
        db.execute(
            "UPDATE task_agent_runs SET waiting = 0, stops = ? WHERE task_id = ?",
            (stops, task_id),
        )


def test_a_task_left_working_when_qbot_stopped_resumes_when_it_starts(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    with _qbot(settings, authenticator, Script("Before.")) as (client, _):
        task = _ended(client, _ask(client)["id"])
        _leave_working(client, task["id"], stops=0)

    with _qbot(settings, authenticator, Script("After."), register=False) as (client, agent):
        view = _until(client, task["id"], lambda view: view["status"] == "done")

    assert view["answer"] == "After."
    [request] = agent.requests
    assert request.resume


def test_a_task_that_already_resumed_and_is_left_working_fails_when_qbot_starts(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    with _qbot(settings, authenticator, Script("Before.")) as (client, _):
        task = _ended(client, _ask(client)["id"])
        _leave_working(client, task["id"], stops=1)

    with _qbot(settings, authenticator, Script(), register=False) as (client, agent):
        view = client.get(f"/api/tasks/{task['id']}").json()

    assert (view["status"], view["failure"]) == ("failed", STOPPED_TWICE)
    assert agent.requests == []


def test_the_agents_status_needs_the_owners_session(client: TestClient) -> None:
    assert client.get("/api/agent").status_code == 401


@pytest.mark.parametrize("words", [WAITING, STOPPED_TWICE])
def test_the_words_are_one_line(words: str) -> None:
    assert "\n" not in words


@pytest.mark.anyio
async def test_an_agent_that_cant_reach_the_gateway_stops_without_failing_the_task() -> None:
    """So the app resumes the Task instead of failing it (a dead relay is the agent being down)."""

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    emitted: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        emitted.append(event)

    request = TaskRequest(
        task_id="t1",
        thread_id="t1",
        text="Hi",
        system_prompt="You are qbot.",
        model=MODEL,
        key="k" * 64,
        resume=True,
    )
    gateway = GatewayClient(request.key, transport=httpx.MockTransport(unreachable))
    with pytest.raises(httpx.TransportError):
        await run_task(request, gateway=gateway, model=scripted("never"), emit=emit)
    await gateway.aclose()

    assert emitted == []
