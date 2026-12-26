"""Conversations: Tasks that follow on from each other. Each one is a deepagents thread, saved
through the gateway, so a follow-up sees the earlier turns. A message sent while a Task of the
Conversation works waits for it, and they run in order. The agent runs in-process on scripted
models, through the real gateway."""

import json
import time
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

import support.approval_area
import support.closing_area
from qbot.agent.fake_model import scripted
from qbot.agent.protocol import ModelChoice, TaskRequest
from qbot.gateway import Gateway
from qbot.gateway.grants import Grant
from qbot.gateway.tools import ToolRegistry, discover_tools
from qbot.settings import Settings
from qbot.tasks.context import context_tokens
from qbot.tasks.prompt import system_prompt
from qbot.tasks.runner import InProcessAgentRunner
from qbot.tasks.service import QUEUED, WAITING
from support.agents import DyingAgent, Script, TalkingModels
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner, sign_in
from support.closing_area.connections.gateway_tools import CALLS


@pytest.fixture
def models() -> TalkingModels:
    return TalkingModels()


@pytest.fixture
def chat(
    settings: Settings, authenticator: SoftAuthenticator, models: TalkingModels, clock: FakeClock
) -> Iterator[TestClient]:
    with local_client(
        settings, clock=clock, agent_runner=lambda gateway: InProcessAgentRunner(gateway, models)
    ) as client:
        register_owner(client, authenticator)
        yield client


def _ask(client: TestClient, text: str, conversation: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"text": text}
    if conversation is not None:
        body["conversation"] = conversation
    response = client.post("/api/tasks", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _ended(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] not in {"working", "queued", "waiting"}:
            return view
        time.sleep(0.02)
    raise AssertionError("The Task didn't end.")


def test_a_follow_up_sees_the_earlier_turns(chat: TestClient, models: TalkingModels) -> None:
    first = _ask(chat, "Which questionnaire?")
    assert first["conversationId"]
    _ended(chat, first["id"])

    follow_up = _ask(chat, "The audit one", first["conversationId"])
    done = _ended(chat, follow_up["id"])

    assert done["answer"] == "Answer to The audit one"
    assert done["conversationId"] == first["conversationId"]
    sent = models.sent("The audit one")
    assert "Which questionnaire?" in sent
    assert "Answer to Which questionnaire?" in sent


def test_a_message_without_a_conversation_starts_a_new_one(
    chat: TestClient, models: TalkingModels
) -> None:
    first = _ask(chat, "Which questionnaire?")
    _ended(chat, first["id"])

    other = _ask(chat, "Something else")
    _ended(chat, other["id"])

    assert other["conversationId"] != first["conversationId"]
    assert "Which questionnaire?" not in models.sent("Something else")


def test_a_message_to_an_unknown_conversation_is_refused(chat: TestClient) -> None:
    response = chat.post("/api/tasks", json={"text": "Hi", "conversation": "gone"})

    assert response.status_code == 404
    assert response.json() == {
        "detail": "That conversation isn't there any more: start a new chat."
    }
    assert chat.get("/api/tasks", params={"conversation": "gone"}).status_code == 404


def _wait_until(check: Any) -> None:
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline, "It didn't happen."
        time.sleep(0.02)


def test_messages_sent_while_a_task_works_are_queued_and_run_in_order(
    chat: TestClient, models: TalkingModels
) -> None:
    release = models.hold("Find my flight")
    first = _ask(chat, "Find my flight")
    conversation = first["conversationId"]

    second = _ask(chat, "And the hotel", conversation)
    third = _ask(chat, "And a taxi", conversation)

    assert (second["status"], third["status"]) == ("queued", "queued")
    listed = chat.get("/api/tasks", params={"conversation": conversation}).json()
    assert [(t["text"], t["status"]) for t in listed] == [
        ("Find my flight", "working"),
        ("And the hotel", "queued"),
        ("And a taxi", "queued"),
    ]
    # Another Conversation doesn't wait.
    other = _ask(chat, "What's the weather?")
    assert other["status"] == "working"

    release.set()
    done = [_ended(chat, task["id"]) for task in (first, second, third)]

    assert [task["answer"] for task in done] == [
        "Answer to Find my flight",
        "Answer to And the hotel",
        "Answer to And a taxi",
    ]
    assert done[1]["startedAt"] >= done[0]["endedAt"]
    assert done[2]["startedAt"] >= done[1]["endedAt"]
    # Each queued message saw the answers before it.
    assert "Answer to And the hotel" in models.sent("And a taxi")
    assert [t for t, _ in models.seen if t != "What's the weather?"] == [
        "Find my flight",
        "And the hotel",
        "And a taxi",
    ]


def test_a_queued_message_can_be_followed_until_it_is_answered(
    chat: TestClient, models: TalkingModels
) -> None:
    release = models.hold("Find my flight")
    first = _ask(chat, "Find my flight")
    queued = _ask(chat, "And the hotel", first["conversationId"])

    release.set()
    statuses: list[str] = []
    with chat.stream("GET", f"/api/tasks/{queued['id']}/events") as response:
        for line in response.iter_lines():
            if line.startswith("data: "):
                statuses.append(json.loads(line.removeprefix("data: "))["status"])

    assert statuses[-1] == "done"
    assert set(statuses) <= {"queued", "working", "done"}


def test_past_conversations_are_listed_latest_first(chat: TestClient, clock: FakeClock) -> None:
    first = _ask(chat, "Which   questionnaire?\nThe long one")
    _ended(chat, first["id"])
    clock.advance(timedelta(minutes=1))
    other = _ask(chat, "x" * 120)
    _ended(chat, other["id"])
    clock.advance(timedelta(minutes=1))
    _ended(chat, _ask(chat, "The audit one", first["conversationId"])["id"])

    listed = chat.get("/api/conversations").json()

    assert listed["count"] == 2
    [latest, older] = listed["conversations"]
    assert latest["id"] == first["conversationId"]
    assert latest["title"] == "Which questionnaire? The long one"
    assert latest["taskCount"] == 2
    assert older["title"] == "x" * 79 + "…"
    assert older["taskCount"] == 1
    assert set(latest) == {"id", "title", "startedAt", "activeAt", "taskCount"}


def test_a_restart_keeps_conversations(
    settings: Settings, authenticator: SoftAuthenticator, models: TalkingModels
) -> None:
    def runner(gateway: Any) -> InProcessAgentRunner:
        return InProcessAgentRunner(gateway, models)

    with local_client(settings, agent_runner=runner) as client:
        register_owner(client, authenticator)
        first = _ask(client, "Which questionnaire?")
        _ended(client, first["id"])

    with local_client(settings, agent_runner=runner) as client:
        sign_in(client, authenticator)
        listed = client.get("/api/conversations").json()
        follow_up = _ask(client, "The audit one", first["conversationId"])
        _ended(client, follow_up["id"])

    assert [c["id"] for c in listed["conversations"]] == [first["conversationId"]]
    assert "Answer to Which questionnaire?" in models.sent("The audit one")


def test_queued_messages_run_after_a_restart(
    settings: Settings, authenticator: SoftAuthenticator, models: TalkingModels
) -> None:
    def runner(gateway: Any) -> InProcessAgentRunner:
        return InProcessAgentRunner(gateway, models)

    release = models.hold("Find my flight")
    with local_client(settings, agent_runner=runner) as client:
        register_owner(client, authenticator)
        first = _ask(client, "Find my flight")
        queued = _ask(client, "And the hotel", first["conversationId"])
        _wait_until(lambda: models.sent("Find my flight"))
        cookies = dict(client.cookies)

    # The same browser, still signed in, once qbot is back: the Task in flight resumes (#6),
    # and the message queued behind it waits for it, then runs.
    with local_client(settings, agent_runner=runner, cookies=cookies) as client:
        assert client.get(f"/api/tasks/{queued['id']}").json()["status"] == "queued"
        release.set()
        done = [_ended(client, task["id"]) for task in (first, queued)]

    assert [task["answer"] for task in done] == [
        "Answer to Find my flight",
        "Answer to And the hotel",
    ]
    assert [t for t, _ in models.seen][-1] == "And the hotel"


class _PrivateReader:
    """The in-process agent, where a Task asking "Read my notes" reads something private (as a
    Note search will, #14), and every request is remembered."""

    def __init__(self, gateway: Gateway, models: TalkingModels) -> None:
        self._gateway = gateway
        self._agent = InProcessAgentRunner(gateway, models)
        self.requests: list[TaskRequest] = []
        self.grants: list[Grant] = []

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        self.requests.append(request)
        grant = self._gateway.grants.find(request.key)
        assert grant is not None
        self.grants.append(grant)
        if request.text == "Read my notes":
            grant.read_private = True
        async for line in self._agent.run(request):
            yield line


def test_a_conversation_remembers_a_private_read_and_its_next_task_starts_with_it(
    settings: Settings, authenticator: SoftAuthenticator, models: TalkingModels
) -> None:
    agents: list[_PrivateReader] = []

    def runner(gateway: Gateway) -> _PrivateReader:
        agents.append(_PrivateReader(gateway, models))
        return agents[-1]

    with local_client(settings, agent_runner=runner) as client:
        register_owner(client, authenticator)
        first = _ask(client, "What's on today?")
        _ended(client, first["id"])
        _ended(client, _ask(client, "Read my notes", first["conversationId"])["id"])
        _ended(client, _ask(client, "Summarise them", first["conversationId"])["id"])
        _ended(client, _ask(client, "Something new")["id"])
        cookies = dict(client.cookies)

    # After a restart, the Conversation still remembers.
    with local_client(settings, agent_runner=runner, cookies=cookies) as client:
        _ended(client, _ask(client, "And tomorrow?", first["conversationId"])["id"])

    requests = [r for agent in agents for r in agent.requests]
    grants = [g for agent in agents for g in agent.grants]
    assert [(r.text, r.read_private) for r in requests] == [
        ("What's on today?", False),
        ("Read my notes", False),
        ("Summarise them", True),
        ("Something new", False),
        ("And tomorrow?", True),
    ]
    assert grants[2].read_private
    assert grants[4].read_private
    assert not grants[3].read_private


def _calls(name: str) -> BaseChatModel:
    """A model that calls the closing area's `name` tool once, then answers."""
    call = {"name": name, "args": {"text": "hi"}, "id": f"{name}-1"}
    return scripted(AIMessage(content="", tool_calls=[call]), "Done.")


def test_after_a_private_read_a_follow_up_starts_with_other_operators_tools_closed(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    CALLS.clear()
    closing = discover_tools(support.closing_area).all()
    tools = ToolRegistry([t for t in closing if t.name in {"read_notes", "post_message"}])

    def model(request: TaskRequest) -> BaseChatModel:
        return _calls("read_notes" if request.text == "Read my notes" else "post_message")

    with local_client(
        settings,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, model),
        gateway_tools=tools,
    ) as client:
        register_owner(client, authenticator)
        read = _ask(client, "Read my notes")
        _ended(client, read["id"])
        follow_up = _ended(client, _ask(client, "Post it", read["conversationId"])["id"])
        elsewhere = _ended(client, _ask(client, "Post it")["id"])

    assert follow_up["lines"] == ["Skipped Slack (post_message): closed after a private read"]
    assert elsewhere["lines"] == []
    assert CALLS == ["read_notes: hi", "post_message: hi"]
    CALLS.clear()


def test_the_agent_is_told_the_conversations_thread_and_the_models_context(
    settings: Settings, authenticator: SoftAuthenticator, models: TalkingModels
) -> None:
    agents: list[_PrivateReader] = []

    def runner(gateway: Gateway) -> _PrivateReader:
        agents.append(_PrivateReader(gateway, models))
        return agents[-1]

    with local_client(settings, agent_runner=runner) as client:
        register_owner(client, authenticator)
        first = _ask(client, "Hi")
        _ended(client, first["id"])
        _ended(client, _ask(client, "Again", first["conversationId"])["id"])

    [one, two] = agents[0].requests
    assert one.thread_id == two.thread_id == first["conversationId"]
    assert one.task_id != two.task_id
    assert one.context_tokens == 200_000


def test_the_system_prompt_says_a_follow_up_may_refer_to_earlier_turns() -> None:
    prompt = system_prompt(datetime(2026, 12, 19, 9, 0, tzinfo=UTC))

    assert "a follow-up may refer to them" in prompt


def test_the_system_prompt_says_to_look_things_up_or_ask_first() -> None:
    # qbot#72: a trip request was answered from general knowledge after reading the Notes first.
    prompt = system_prompt(datetime(2026, 12, 19, 9, 0, tzinfo=UTC))

    assert "never from general knowledge alone" in prompt
    assert "ask for all of it in one question with ask_owner and do nothing else" in prompt
    assert "do the web research first" in prompt


def test_the_system_prompt_says_to_look_up_rather_than_offer_to() -> None:
    # qbot#80: asked for a ticker, it answered from memory and offered to fetch the quote.
    prompt = system_prompt(datetime(2026, 12, 23, 19, 0, tzinfo=UTC))

    assert "Never offer to look up what you can look up now: do it" in prompt
    assert "When you name a video, article, listing or product you found, link it" in prompt
    assert "give the current figure from a tool" in prompt


def test_the_system_prompt_says_to_search_before_clicking_through_the_browser() -> None:
    # qbot#76: a price check spent its steps on a site's filters and never answered.
    prompt = system_prompt(datetime(2026, 12, 23, 7, 0, tzinfo=UTC))

    assert "Open the Browser only when a page has to be clicked through" in prompt
    assert "stop and answer with what you have" in prompt


def test_the_system_prompts_today_is_in_the_owners_time_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The same zone as To-dos' "today" and Schedules: QBOT_TIME_ZONE, not the process's own.
    monkeypatch.setenv("QBOT_TIME_ZONE", "Pacific/Kiritimati")

    prompt = system_prompt(datetime(2026, 12, 19, 23, 30, tzinfo=UTC))

    assert "Today is Sunday, 20 December 2026, and the time is 13:30 (+14)." in prompt


def test_the_demo_models_follow_up_answer_names_the_earlier_turns(owner: TestClient) -> None:
    first = _ask(owner, "What should I pack for Lisbon?")
    assert "Earlier in this conversation" not in (_ended(owner, first["id"])["answer"] or "")

    follow_up = _ask(owner, "And for Porto?", first["conversationId"])
    answer = _ended(owner, follow_up["id"])["answer"]

    assert answer.startswith("## A scripted answer")
    assert answer.endswith(
        "Earlier in this conversation (1 turn): *What should I pack for Lisbon?*"
    )


def test_while_the_agent_is_down_a_follow_up_waits_behind_its_conversations_task(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def reply(messages: list[BaseMessage]) -> str:
        return f"Answer to {[m.text for m in messages if isinstance(m, HumanMessage)][-1]}"

    script = Script(reply=reply)
    agents: list[DyingAgent] = []

    def runner(gateway: Gateway) -> DyingAgent:
        agents.append(DyingAgent(gateway, script))
        return agents[-1]

    with local_client(settings, agent_runner=runner) as client:
        register_owner(client, authenticator)
        app = client.app
        assert isinstance(app, FastAPI)
        app.state.tasks.agent.retry_every = 0.02
        agents[0].down = "Docker isn't running."
        first = _ask(client, "Find my flight")
        _wait_until(lambda: client.get(f"/api/tasks/{first['id']}").json()["notice"] == WAITING)
        follow_up = _ask(client, "And the hotel", first["conversationId"])
        assert (follow_up["status"], follow_up["notice"]) == ("queued", QUEUED)

        agents[0].down = None
        done = [_ended(client, task["id"]) for task in (first, follow_up)]

    assert [task["answer"] for task in done] == [
        "Answer to Find my flight",
        "Answer to And the hotel",
    ]
    assert any("Answer to Find my flight" in m.text for m in script.seen[-1])


class _AsksFirst:
    """An agent that, asked to "Tell Dana…", first proposes sending her a message (its Task waits
    for the Owner), and answers once decided; it answers anything else at once."""

    def __init__(self) -> None:
        self.requests: list[TaskRequest] = []

    async def run(self, request: TaskRequest) -> AsyncIterator[str]:
        self.requests.append(request)
        if request.text.startswith("Tell Dana") and request.decisions is None:
            call = {"tool": "send_message", "arguments": {"to": "Dana", "text": "Running late."}}
            yield json.dumps(
                {"type": "paused", "interrupts": [{"id": "interrupt-1", "actions": [call]}]}
            )
            return
        yield json.dumps({"type": "answer", "text": f"Answer to {request.text}"})


def test_a_follow_up_waits_while_its_conversations_task_waits_for_the_owner(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    # The rule for a Proposal still waiting in a Conversation's thread: no new Task starts in
    # that thread until the Owner decides it and its Task ends; the follow-up queues behind it.
    agent = _AsksFirst()
    with local_client(
        settings, agent_runner=lambda _: agent, gateway_tools=discover_tools(support.approval_area)
    ) as client:
        register_owner(client, authenticator)
        first = _ask(client, "Tell Dana I'm running late")
        _wait_until(lambda: client.get(f"/api/tasks/{first['id']}").json()["status"] == "waiting")

        follow_up = _ask(client, "And Sam too", first["conversationId"])
        assert (follow_up["status"], follow_up["notice"]) == ("queued", QUEUED)
        assert [r.text for r in agent.requests] == ["Tell Dana I'm running late"]

        [proposal] = client.get("/api/inbox").json()["proposals"]
        # The Inbox links a Proposal to its Task's Conversation.
        assert proposal["conversationId"] == first["conversationId"]
        assert client.post(f"/api/inbox/{proposal['id']}/approve").status_code == 200
        done = [_ended(client, task["id"]) for task in (first, follow_up)]

    assert [task["answer"] for task in done] == [
        "Answer to Tell Dana I'm running late",
        "Answer to And Sam too",
    ]
    assert [(r.text, r.decisions is not None) for r in agent.requests] == [
        ("Tell Dana I'm running late", False),
        ("Tell Dana I'm running late", True),
        ("And Sam too", False),
    ]
    assert len({r.thread_id for r in agent.requests}) == 1


def test_summarisation_counts_claudes_context_up_to_200k_and_leaves_ollama_to_its_num_ctx() -> None:
    assert context_tokens(ModelChoice(provider="anthropic", name="claude-opus-5-5")) == 200_000
    ollama = ModelChoice(provider="ollama", name="qwen3:8b", context_tokens=16_384)
    assert context_tokens(ollama) is None
