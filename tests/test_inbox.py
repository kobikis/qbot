"""The Inbox: a gateway tool marked for approval pauses its Task through deepagents'
`interrupt_on` (ADR-0003); the Proposal waits in the Inbox; Approve runs the tool once and Reject
tells the model it was refused. The agent runs in-process on a fake model, through the gateway."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import support.approval_area
import support.flaky_approval_area
import support.flaky_approval_area.flaky_send.gateway_tools as flaky
from qbot.agent.fake_model import scripted
from qbot.agent.protocol import GATEWAY_URL, Decision, TaskRequest
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.tools import Approved, ToolRegistry, discover_tools
from qbot.inbox import store as inbox_store
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner
from support.agents import DyingAgent, Script
from support.approval_area.demo_reply.gateway_tools import REPLIES, Ran
from support.approval_area.demo_send.gateway_tools import SENT
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner, sign_in
from support.fakes import MemorySecretStore
from support.gateway import MODEL, agent_client, open_task
from support.proposing_model import proposing, reply_call, send_call

Model = Callable[..., Any]


@pytest.fixture(autouse=True)
def _nothing_sent() -> Iterator[None]:
    SENT.clear()
    yield
    SENT.clear()


def _app(client: TestClient) -> FastAPI:
    app = client.app
    assert isinstance(app, FastAPI)
    return app


def _tools() -> ToolRegistry:
    return discover_tools(support.approval_area)


class App:
    """The app on one data dir: started again with `restart()`, as after a reboot."""

    def __init__(self, settings: Settings, authenticator: SoftAuthenticator, model: Model) -> None:
        self.settings = settings
        self.authenticator = authenticator
        self.model = model
        self.secret_store = MemorySecretStore()
        self.clock = FakeClock()
        self._open: Any = None
        self.client = self._start(first=True)

    def _start(self, *, first: bool) -> TestClient:
        self._open = local_client(
            self.settings,
            secret_store=self.secret_store,
            clock=self.clock,
            agent_runner=lambda gateway: InProcessAgentRunner(gateway, self.model),
            gateway_tools=_tools(),
        )
        client = self._open.__enter__()
        if first:
            register_owner(client, self.authenticator)
        else:
            sign_in(client, self.authenticator)
        return client

    def restart(self) -> TestClient:
        self.close()
        self.client = self._start(first=False)
        return self.client

    def close(self) -> None:
        if self._open is not None:
            self._open.__exit__(None, None, None)
            self._open = None


@pytest.fixture
def make_app(
    settings: Settings, authenticator: SoftAuthenticator
) -> Iterator[Callable[[Model], App]]:
    apps: list[App] = []

    def make(model: Model) -> App:
        app = App(settings, authenticator, model)
        apps.append(app)
        return app

    yield make
    for app in apps:
        app.close()


def _ask(client: TestClient, text: str = "Tell Dana I'm running late") -> dict[str, Any]:
    response = client.post("/api/tasks", json={"text": text})
    assert response.status_code == 201, response.text
    return response.json()


def _settled(client: TestClient, task_id: str) -> dict[str, Any]:
    """The Task once it stops working: done, failed, or waiting for the Owner."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] != "working":
            return view
        time.sleep(0.02)
    raise AssertionError("The Task kept working.")


def _inbox(client: TestClient) -> list[dict[str, Any]]:
    response = client.get("/api/inbox")
    assert response.status_code == 200, response.text
    return response.json()["proposals"]


def test_a_tool_marked_for_approval_proposes_and_its_task_waits(
    make_app: Callable[[Model], App],
) -> None:
    client = make_app(proposing()).client

    task = _settled(client, _ask(client)["id"])

    assert task["status"] == "waiting"
    assert task["answer"] is None
    assert SENT == []
    [proposal] = _inbox(client)
    assert proposal["status"] == "waiting"
    assert proposal["kind"] == "message"
    assert proposal["kindLabel"] == "Message"
    assert proposal["title"] == "Send a message to Dana"
    assert proposal["detail"] == "Running late."
    assert proposal["taskId"] == task["id"]
    assert proposal["taskText"] == "Tell Dana I'm running late"
    assert proposal["decidedAt"] is None


def _until(client: TestClient, task_id: str, status: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    view: dict[str, Any] = {}
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] == status:
            return view
        time.sleep(0.02)
    raise AssertionError(f"The Task never got to {status}: {view}")


def _decide(client: TestClient, proposal_id: str, decision: str) -> dict[str, Any]:
    response = client.post(f"/api/inbox/{proposal_id}/{decision}")
    assert response.status_code == 200, response.text
    return response.json()


def test_approve_runs_the_tool_once_and_the_task_answers(
    make_app: Callable[[Model], App],
) -> None:
    client = make_app(proposing()).client
    task = _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)

    approved = _decide(client, proposal["id"], "approve")
    done = _until(client, task["id"], "done")

    assert approved["status"] == "approved"
    assert approved["decidedAt"] is not None
    assert SENT == ["Dana: Running late."]
    assert done["answer"] == "Approved: Sent to Dana."
    assert done["lines"] == ["Sent 1 message to Dana."]
    assert [step["text"] for step in done["steps"]] == ["Proposing a message"]
    [decided] = _inbox(client)
    assert decided["status"] == "approved"
    again = client.post(f"/api/inbox/{proposal['id']}/approve")
    assert again.status_code == 409
    assert again.json() == {"detail": "That Proposal was already approved."}
    assert client.post(f"/api/inbox/{proposal['id']}/reject").status_code == 409
    assert SENT == ["Dana: Running late."]


def test_an_answer_written_before_the_owner_decided_is_kept(
    make_app: Callable[[Model], App],
) -> None:
    # The run that carries on after the decision is a new one, maybe in another container.
    plan = "Dana's meeting moved, so tell her you're running late. " * 8

    def model(request: TaskRequest) -> Any:
        if request.decisions is not None:
            return scripted("Sent it.")
        return scripted(AIMessage(content=plan, tool_calls=[send_call()]))

    client = make_app(model).client
    task = _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)

    _decide(client, proposal["id"], "approve")

    assert _until(client, task["id"], "done")["answer"] == f"{plan.strip()}\n\nSent it."


def test_reject_tells_the_model_it_was_refused_and_nothing_runs(
    make_app: Callable[[Model], App],
) -> None:
    client = make_app(proposing()).client
    task = _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)

    rejected = _decide(client, proposal["id"], "reject")
    done = _until(client, task["id"], "done")

    assert rejected["status"] == "rejected"
    assert SENT == []
    assert done["answer"] == (
        "Rejected: User rejected the tool call for `send_message` with reason: The Owner "
        "rejected this in the Inbox, so it wasn't done. Don't propose it again unless the "
        "Owner asks."
    )
    assert done["lines"] == []


def test_an_unknown_proposal_is_not_found(make_app: Callable[[Model], App]) -> None:
    client = make_app(proposing()).client

    response = client.post("/api/inbox/nope/approve")

    assert response.status_code == 404
    assert response.json() == {"detail": "There's no such Proposal."}


@pytest.mark.parametrize(
    ("decision", "answer", "sent"),
    [
        ("approve", "Approved: Sent to Dana.", ["Dana: Running late."]),
        ("reject", "Rejected: User rejected the tool call", []),
    ],
)
def test_a_waiting_proposal_still_resumes_after_a_restart(
    make_app: Callable[[Model], App], decision: str, answer: str, sent: list[str]
) -> None:
    app = make_app(proposing())
    task = _settled(app.client, _ask(app.client)["id"])

    client = app.restart()

    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "waiting"
    [proposal] = _inbox(client)
    assert proposal["status"] == "waiting"
    _decide(client, proposal["id"], decision)
    done = _until(client, task["id"], "done")
    assert done["answer"].startswith(answer)
    assert sent == SENT


def _call(client: TestClient, to: str = "Dana", text: str = "Running late.") -> Any:
    return client.post(
        "/tools/call", json={"name": "send_message", "arguments": {"to": to, "text": text}}
    )


def test_the_gateway_refuses_a_call_the_owner_didnt_approve(
    make_app: Callable[[Model], App],
) -> None:
    # An agent that skips the pause (or a Subagent without it) can't run the tool.
    gateway = _app(make_app(proposing()).client).state.gateway
    with agent_client(gateway, open_task(gateway)) as agent:
        refused = _call(agent)

    assert refused.status_code == 403
    assert refused.json() == {
        "detail": "send_message only runs once the Owner approves it in the Inbox, and only as "
        "approved. Call it as proposed and wait for the Owner's decision."
    }
    assert SENT == []


class RunsRunner:
    """An agent that writes the next list of lines on each run (pausing, then answering…), and
    remembers each request."""

    def __init__(self, *runs: list[str]) -> None:
        self.runs = list(runs)
        self.requests: list[TaskRequest] = []

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        self.requests.append(request)
        for line in self.runs.pop(0) if self.runs else []:
            yield line


def _paused(*actions: tuple[str, dict[str, Any]], interrupt: str = "interrupt-1") -> str:
    return json.dumps(
        {
            "type": "paused",
            "interrupts": [
                {"id": interrupt, "actions": [{"tool": t, "arguments": a} for t, a in actions]}
            ],
        }
    )


SEND = ("send_message", {"to": "Dana", "text": "Running late."})
ANSWER = json.dumps({"type": "answer", "text": "Done."})


@pytest.fixture
def runs_app(settings: Settings, authenticator: SoftAuthenticator, request: pytest.FixtureRequest):
    runner: RunsRunner = request.param
    with local_client(settings, agent_runner=lambda _: runner, gateway_tools=_tools()) as client:
        register_owner(client, authenticator)
        yield client, runner


@pytest.mark.parametrize("runs_app", [RunsRunner([_paused(SEND)], [ANSWER])], indirect=True)
def test_an_approved_call_runs_once_and_only_as_approved(
    runs_app: tuple[TestClient, RunsRunner],
) -> None:
    client, runner = runs_app
    task = _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)
    _decide(client, proposal["id"], "approve")
    _until(client, task["id"], "done")  # its resumed run answered without calling it

    gateway = _app(client).state.gateway
    # A later Task of the same Conversation (its thread) can't use the approval.
    with agent_client(gateway, gateway.open("later", task["conversationId"], MODEL)) as agent:
        later = _call(agent)
    # The Task that proposed it can, once, and only as approved.
    with agent_client(gateway, gateway.open(task["id"], task["conversationId"], MODEL)) as agent:
        other = _call(agent, text="Not coming at all.")
        first = _call(agent)
        second = _call(agent)

    assert later.status_code == 403
    assert [other.status_code, first.status_code, second.status_code] == [403, 200, 403]
    assert SENT == ["Dana: Running late."]
    assert runner.requests[1].decisions == {"interrupt-1": [Decision(type="approve")]}


def test_a_pause_with_two_calls_resumes_once_both_are_decided(
    make_app: Callable[[Model], App],
) -> None:
    app = make_app(
        proposing(
            send_call("c1", "Dana", "Running late."), send_call("c2", "Sam", "Start without me.")
        )
    )
    client = app.client
    task = _settled(client, _ask(client)["id"])
    first, second = _inbox(client)
    assert [first["title"], second["title"]] == ["Send a message to Dana", "Send a message to Sam"]

    _decide(client, second["id"], "reject")
    assert client.get(f"/api/tasks/{task['id']}").json()["status"] == "waiting"
    app.clock.advance(timedelta(minutes=1))
    _decide(client, first["id"], "approve")
    done = _until(client, task["id"], "done")

    assert SENT == ["Dana: Running late."]
    assert "Approved: Sent to Dana." in done["answer"]
    assert "Rejected: User rejected the tool call for `send_message`" in done["answer"]
    # Decided, newest first.
    assert [p["title"] for p in _inbox(client)] == [
        "Send a message to Dana",
        "Send a message to Sam",
    ]


@pytest.mark.parametrize(
    "runs_app",
    [
        RunsRunner(
            [
                _paused(
                    ("search_web", {"query": "x"}),  # not a tool marked for approval
                    ("send_message", {"to": "Dana", "text": "x", "cc": "everyone"}),
                    ("send_message", {"to": "nobody", "text": "x"}),  # describe refuses it
                    SEND,
                )
            ],
            [ANSWER],
        )
    ],
    indirect=True,
)
def test_calls_the_owner_cant_decide_are_refused_before_the_inbox(
    runs_app: tuple[TestClient, RunsRunner],
) -> None:
    client, runner = runs_app
    task = _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)
    assert proposal["title"] == "Send a message to Dana"

    _decide(client, proposal["id"], "approve")
    _until(client, task["id"], "done")

    assert runner.requests[1].decisions == {
        "interrupt-1": [
            Decision(
                type="reject",
                message="qbot has no tool named search_web that waits for approval.",
            ),
            Decision(
                type="reject",
                message="Those arguments don't fit: cc: Extra inputs are not permitted.",
            ),
            Decision(type="reject", message="There's nobody to send it to."),
            Decision(type="approve"),
        ]
    }


@pytest.mark.parametrize(
    "runs_app",
    [RunsRunner([_paused(("search_web", {"query": "x"}))], [ANSWER])],
    indirect=True,
)
def test_a_pause_with_nothing_for_the_owner_resumes_at_once(
    runs_app: tuple[TestClient, RunsRunner],
) -> None:
    client, runner = runs_app

    done = _until(client, _ask(client)["id"], "done")

    assert done["answer"] == "Done."
    assert _inbox(client) == []
    assert runner.requests[1].decisions is not None


@pytest.mark.parametrize(
    "runs_app",
    [RunsRunner([_paused(*[(SEND[0], {"to": f"P{n}", "text": "x"}) for n in range(7)])], [ANSWER])],
    indirect=True,
)
def test_one_task_proposes_at_most_five_things(runs_app: tuple[TestClient, RunsRunner]) -> None:
    client, runner = runs_app
    task = _settled(client, _ask(client)["id"])

    waiting = _inbox(client)
    assert len(waiting) == 5
    for proposal in waiting:
        _decide(client, proposal["id"], "reject")
    _until(client, task["id"], "done")

    assert runner.requests[1].decisions is not None
    sixth = runner.requests[1].decisions["interrupt-1"][5]
    assert sixth.message == (
        "This Task has already proposed 5 things, the most one Task may. Answer with what you have."
    )


@pytest.mark.parametrize(
    "runs_app",
    [RunsRunner([json.dumps({"type": "paused", "interrupts": []})])],
    indirect=True,
)
def test_a_pause_the_app_cant_follow_fails_the_task(
    runs_app: tuple[TestClient, RunsRunner],
) -> None:
    client, _ = runs_app

    failed = _until(client, _ask(client)["id"], "failed")

    assert failed["failure"] == "qbot's agent paused in a way qbot can't follow."


@pytest.fixture
def dying(
    settings: Settings, authenticator: SoftAuthenticator
) -> Iterator[tuple[TestClient, Script, list[DyingAgent]]]:
    """The real agent on a shared script, which tests can kill mid-run or keep from starting."""
    script = Script(AIMessage(content="", tool_calls=[send_call()]), "Done.", die_at=[2])
    agents: list[DyingAgent] = []

    def runner(gateway: Gateway) -> DyingAgent:
        agents.append(DyingAgent(gateway, script))
        return agents[-1]

    with local_client(settings, agent_runner=runner, gateway_tools=_tools()) as client:
        register_owner(client, authenticator)
        _app(client).state.tasks.agent.retry_every = 0.05
        yield client, script, agents


def test_an_agent_stop_after_approval_resumes_without_proposing_again(
    dying: tuple[TestClient, Script, list[DyingAgent]],
) -> None:
    client, _, [agent] = dying
    task = _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)

    _decide(client, proposal["id"], "approve")  # its run sends, then dies at the next model call
    done = _until(client, task["id"], "done")

    asked, decided, resumed = agent.requests
    assert (asked.resume, asked.decisions) == (False, None)
    assert decided.decisions is not None
    assert resumed.resume is True
    assert done["answer"] == "Done."
    assert SENT == ["Dana: Running late."]
    assert [p["status"] for p in _inbox(client)] == ["approved"]


def test_a_decision_while_the_agent_is_down_queues_the_task(
    dying: tuple[TestClient, Script, list[DyingAgent]],
) -> None:
    client, script, [agent] = dying
    script.die_at = set()
    task = _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)
    agent.down = "Docker Desktop isn't running."

    _decide(client, proposal["id"], "approve")
    queued = _until(client, task["id"], "queued")
    agent.down = None
    done = _until(client, task["id"], "done")

    assert queued["notice"] is not None
    assert done["answer"] == "Done."
    assert SENT == ["Dana: Running late."]


def test_a_task_whose_agent_comes_back_as_the_owner_decides_isnt_left_queued(
    dying: tuple[TestClient, Script, list[DyingAgent]],
) -> None:
    client, script, [agent] = dying
    script.die_at = set()
    script.messages.append("Done too.")
    task = _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)
    agent.down = "Docker Desktop isn't running."
    other = _until(client, _ask(client, "Anything new?")["id"], "queued")
    state, portal = _app(client).state, client.portal
    assert portal is not None

    # The decision is still being saved when the agent is found to be back.
    with state.database.connect() as db:
        inbox_store.decide(db, proposal["id"], approve=True, now="2026-12-19T09:00:00+00:00")
        going_on = portal.start_task_soon(state.tasks.after_decision, task["id"])
        portal.call(asyncio.sleep, 0)  # It has started, and waits for the database.
        agent.down = None
        deadline = time.monotonic() + 5
        while state.tasks.agent_status().state != "up" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert state.tasks.agent_status().state == "up"
        assert not going_on.done()

    assert going_on.result(5) is True
    _until(client, task["id"], "done")
    _until(client, other["id"], "done")
    assert SENT == ["Dana: Running late."]


@pytest.mark.parametrize("name", ["flaky_send_async", "flaky_send_sync"])
def test_an_approved_call_that_fails_can_run_again_in_its_task(
    settings: Settings, authenticator: SoftAuthenticator, name: str
) -> None:
    # The tool refuses its first run: the approval (and its one call) isn't used up by it.
    flaky.SENT.clear()
    flaky.FAILS.clear()
    flaky.FAILS[name] = 1
    runner = RunsRunner([_paused((name, {"to": "Dana"}))], [ANSWER])
    tools = discover_tools(support.flaky_approval_area)
    with local_client(settings, agent_runner=lambda _: runner, gateway_tools=tools) as client:
        register_owner(client, authenticator)
        task = _settled(client, _ask(client)["id"])
        [proposal] = _inbox(client)
        _decide(client, proposal["id"], "approve")
        _until(client, task["id"], "done")

        gateway = _app(client).state.gateway
        grant = gateway.open(task["id"], task["conversationId"], MODEL)
        with agent_client(gateway, grant) as agent:
            call = {"name": name, "arguments": {"to": "Dana"}}
            failed = agent.post("/tools/call", json=call)
            again = agent.post("/tools/call", json=call)
            third = agent.post("/tools/call", json=call)

    assert [failed.status_code, again.status_code] == [502, 200]
    assert third.status_code in (403, 429)
    sent = [f"{name}: Dana"]
    assert sent == flaky.SENT


def test_an_approved_call_cancelled_midway_never_runs_twice(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    # Whether it acted isn't known (here it did), so its approval stays used.
    flaky.SENT.clear()
    runner = RunsRunner([_paused(("slow_send", {"to": "Dana"}))], [ANSWER])
    tools = discover_tools(support.flaky_approval_area)
    call = {"name": "slow_send", "arguments": {"to": "Dana"}}

    async def cancelled(gateway: Gateway, grant: Grant) -> None:
        transport = httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 40000))
        headers = {"authorization": f"Bearer {grant.key}"}
        async with httpx.AsyncClient(
            transport=transport, base_url=GATEWAY_URL, headers=headers
        ) as agent:
            sending = asyncio.create_task(agent.post("/tools/call", json=call))
            async with asyncio.timeout(5):
                while not flaky.SENT:
                    await asyncio.sleep(0.01)
            sending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await sending
            await asyncio.sleep(0.1)  # Time for anything it would still undo.

    with local_client(settings, agent_runner=lambda _: runner, gateway_tools=tools) as client:
        register_owner(client, authenticator)
        task = _settled(client, _ask(client)["id"])
        [proposal] = _inbox(client)
        _decide(client, proposal["id"], "approve")
        _until(client, task["id"], "done")

        gateway = _app(client).state.gateway
        asyncio.run(cancelled(gateway, gateway.open(task["id"], task["conversationId"], MODEL)))
        # The Task resumes with a new grant, and its agent makes the same call again.
        resumed = gateway.open(task["id"], task["conversationId"], MODEL)
        with agent_client(gateway, resumed) as agent:
            again = agent.post("/tools/call", json=call)

    assert again.status_code == 403
    assert flaky.SENT == ["slow_send: Dana"]


# --- A Proposal the Owner may edit, with a second approve button (qbot#55) ---


@pytest.fixture
def replying(make_app: Callable[[Model], App]) -> Iterator[App]:
    REPLIES.clear()
    yield make_app(proposing(reply_call()))
    REPLIES.clear()


def _waiting_reply(app: App) -> tuple[dict[str, Any], dict[str, Any]]:
    task = _settled(app.client, _ask(app.client, "Reply to Dana")["id"])
    [proposal] = _inbox(app.client)
    return task, proposal


def _approve(client: TestClient, proposal_id: str, **body: Any) -> Any:
    return client.post(f"/api/inbox/{proposal_id}/approve", json=body)


def test_an_editable_proposal_shows_its_field_and_both_buttons(replying: App) -> None:
    _, proposal = _waiting_reply(replying)

    assert proposal["kindLabel"] == "Reply"
    assert proposal["title"] == "Reply to Dana"
    assert proposal["detail"] == "To: Dana"
    assert (proposal["approveLabel"], proposal["secondLabel"]) == ("Send", "Save as draft")
    assert proposal["edit"] == {
        "label": "Message",
        "agentText": "Running late, start without me.",
        "maxLength": 200,
        "ownerText": None,
    }
    assert proposal["choice"] is None
    one = replying.client.get(f"/api/inbox/{proposal['id']}")
    assert one.status_code == 200
    assert one.json() == proposal


def test_approving_runs_the_tool_with_the_owners_text(replying: App) -> None:
    task, proposal = _waiting_reply(replying)

    approved = _approve(replying.client, proposal["id"], text="Late, sorry! Go ahead.")
    done = _until(replying.client, task["id"], "done")

    assert approved.status_code == 200, approved.text
    assert approved.json()["choice"] == "approve"
    assert approved.json()["edit"]["ownerText"] == "Late, sorry! Go ahead."
    assert approved.json()["edit"]["agentText"] == "Running late, start without me."
    assert [
        Ran(
            choice="approve",
            to="Dana",
            text="Late, sorry! Go ahead.",
            agent_text="Running late, start without me.",
            edited=True,
        )
    ] == REPLIES
    assert done["answer"] == "Approved: Sent the reply to Dana: Late, sorry! Go ahead."
    with _app(replying.client).state.database.connect() as db:
        decision = inbox_store.approved(db, proposal["id"])
    assert decision == Approved(
        proposal_id=proposal["id"],
        choice="approve",
        agent_text="Running late, start without me.",
        owner_text="Late, sorry! Go ahead.",
    )


def test_the_second_button_runs_the_tool_with_its_own_choice(replying: App) -> None:
    task, proposal = _waiting_reply(replying)

    approved = _approve(replying.client, proposal["id"], choice="second")
    done = _until(replying.client, task["id"], "done")

    assert approved.json()["choice"] == "second"
    assert approved.json()["status"] == "approved"
    assert [
        Ran(
            choice="second",
            to="Dana",
            text="Running late, start without me.",
            agent_text="Running late, start without me.",
            edited=False,
        )
    ] == REPLIES
    assert done["answer"] == (
        "Approved: Saved a draft of the reply to Dana: Running late, start without me."
    )


@pytest.mark.parametrize(
    ("text", "words"),
    [
        (
            "x" * 201,
            "Message is too long: 201 characters, and the most it may be is 200. Nothing was "
            "done: shorten it and try again.",
        ),
        ("", "Message can't be empty. Nothing was done."),
    ],
)
def test_text_that_doesnt_fit_the_tool_is_refused_and_nothing_runs(
    replying: App, text: str, words: str
) -> None:
    task, proposal = _waiting_reply(replying)

    refused = _approve(replying.client, proposal["id"], text=text)

    assert refused.status_code == 422
    assert refused.json() == {"detail": words}
    assert REPLIES == []
    [still] = _inbox(replying.client)
    assert (still["status"], still["edit"]["ownerText"]) == ("waiting", None)
    assert replying.client.get(f"/api/tasks/{task['id']}").json()["status"] == "waiting"
    # It can still be approved with text that fits.
    assert _approve(replying.client, proposal["id"], text="y" * 200).status_code == 200
    _until(replying.client, task["id"], "done")
    assert [ran.text for ran in REPLIES] == ["y" * 200]


def test_a_kind_without_them_takes_no_text_and_no_second_button(
    make_app: Callable[[Model], App],
) -> None:
    client = make_app(proposing()).client
    _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)
    assert (proposal["secondLabel"], proposal["edit"]) == (None, None)

    second = _approve(client, proposal["id"], choice="second")
    edited = _approve(client, proposal["id"], text="Something else.")

    assert (second.status_code, second.json()) == (
        422,
        {"detail": "This Proposal has no such button."},
    )
    assert (edited.status_code, edited.json()) == (
        422,
        {"detail": "This Proposal has nothing to edit."},
    )
    assert SENT == []
    assert _inbox(client)[0]["status"] == "waiting"


def test_one_proposal_is_read_by_its_id(make_app: Callable[[Model], App]) -> None:
    client = make_app(proposing()).client
    _settled(client, _ask(client)["id"])
    [proposal] = _inbox(client)

    assert client.get(f"/api/inbox/{proposal['id']}").json() == proposal
    missing = client.get("/api/inbox/nope")
    assert (missing.status_code, missing.json()) == (404, {"detail": "There's no such Proposal."})
    assert inbox_store.inbox_path(proposal["id"]) == f"/inbox/{proposal['id']}"
