"""Tasks on the model Settings → Model names: the agent's real Claude and Ollama clients,
in-process, call the gateway (no socket), which forwards to fake Anthropic and Ollama servers,
counts what each call used, and stops a Task at its budget."""

import json
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from deepagents.middleware.summarization import compute_summarization_defaults
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage

from qbot.agent.fake_model import plan_call
from qbot.agent.model import gateway_model
from qbot.agent.protocol import ModelChoice, TaskRequest
from qbot.db import Database
from qbot.gateway import Gateway
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.model import settings as model_settings
from qbot.model.catalog import CLAUDE_MODEL_IDS
from qbot.model.task import load_task_model
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner, through_gateway
from support import fake_anthropic, fake_ollama
from support.agents import DyingAgent, Script
from support.authenticator import SoftAuthenticator
from support.clients import FakeClock, local_client, register_owner
from support.fake_anthropic import FakeAnthropic
from support.fake_ollama import FakeOllama
from support.fakes import MemorySecretStore

OWNER_KEY = "sk-ant-api03-the-owners-key"


@pytest.fixture
def anthropic_fake() -> FakeAnthropic:
    # 12,000 tokens in and 500 out on Sonnet 5.6 ($2 and $10 a million): $0.029 a call.
    return FakeAnthropic(OWNER_KEY, usage={"input_tokens": 12_000, "output_tokens": 500})


@pytest.fixture
def ollama_fake() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def owner_on_fakes(
    settings: Settings,
    authenticator: SoftAuthenticator,
    anthropic_fake: FakeAnthropic,
    ollama_fake: FakeOllama,
) -> Iterator[TestClient]:
    store = MemorySecretStore()
    store.write("anthropic-api-key", OWNER_KEY)
    with local_client(
        settings,
        secret_store=store,
        agent_runner=lambda gateway: InProcessAgentRunner(gateway, through_gateway(gateway)),
        anthropic=AnthropicUpstream(transport=httpx.ASGITransport(anthropic_fake.app)),
        ollama_transport=httpx.ASGITransport(ollama_fake.app),
    ) as client:
        register_owner(client, authenticator)
        yield client


def _ask(client: TestClient, text: str, **body: Any) -> dict[str, Any]:
    response = client.post("/api/tasks", json={"text": text, **body})
    assert response.status_code == 201, response.text
    return response.json()


def _ended(client: TestClient, task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task_id}").json()
        if view["status"] in {"done", "failed"}:
            return view
        time.sleep(0.02)
    raise AssertionError("The Task didn't end.")


def _run(client: TestClient, text: str = "Does the gateway work?", **body: Any) -> dict[str, Any]:
    return _ended(client, _ask(client, text, **body)["id"])


# The routing question on Haiku 5.5: 20 tokens in and 1 out ($0.10 and $0.50 a million).
QUESTION_USD = 0.0000025


def test_a_routine_request_runs_on_the_routine_model_and_its_question_is_in_its_cost(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    view = _run(owner_on_fakes)

    assert view["status"] == "done", view["failure"]
    assert view["answer"] == fake_anthropic.ANSWER
    assert view["model"] == "Haiku 5.5"
    # The question, then two calls (the Plan, then the answer), each 12,000 in and 500 out on
    # Haiku 5.5: 2 x $0.00145.
    assert view["cost"] == {
        "usd": pytest.approx(0.0029 + QUESTION_USD, abs=1e-6),
        "inputTokens": 24_020,
        "outputTokens": 1_001,
        "cacheWriteTokens": 0,
        "cacheReadTokens": 0,
    }
    assert [body["model"] for body in anthropic_fake.bodies] == ["claude-haiku-5-5"] * 2
    assert [_effort(body) for body in anthropic_fake.bodies] == ["medium"] * 2
    # The routing question went to the routine model, with the Owner's key, about the message
    # only: no tools, no history.
    [question] = anthropic_fake.classifications
    assert question["model"] == "claude-haiku-5-5"
    assert question["max_tokens"] == 3
    assert "tools" not in question
    [message] = question["messages"]
    assert message["role"] == "user"
    assert "Does the gateway work?" in message["content"]
    assert OWNER_KEY in anthropic_fake.keys


def test_a_harder_request_runs_on_the_model_for_harder_requests(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    anthropic_fake.verdict = "harder"

    view = _run(owner_on_fakes, "Plan a two-week trip to Japan, day by day")

    assert view["status"] == "done", view["failure"]
    assert view["model"] == "Sonnet 5.6"
    assert [body["model"] for body in anthropic_fake.bodies] == ["claude-sonnet-5-6"] * 2
    # At full effort: Sonnet 5.6's own default is medium.
    assert [_effort(body) for body in anthropic_fake.bodies] == ["high"] * 2
    # Two calls on Sonnet 5.6, each 12,000 in and 500 out: 2 x $0.029, and the question.
    assert view["cost"]["usd"] == pytest.approx(0.058 + QUESTION_USD, abs=1e-6)


def test_a_harder_requests_subagent_runs_on_the_routine_model_at_its_price(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    anthropic_fake.verdict = "harder"

    view = _run(owner_on_fakes, "Plan my trip, and hand over the reading")

    assert view["status"] == "done", view["failure"]
    assert view["answer"] == fake_anthropic.ANSWER
    # The agent hands a part over, its Subagent reads and reports, the agent answers.
    assert [(body["model"], _effort(body)) for body in anthropic_fake.bodies] == [
        ("claude-sonnet-5-6", "high"),
        ("claude-haiku-5-5", None),
        ("claude-sonnet-5-6", "high"),
    ]
    assert fake_anthropic.PART in _text(anthropic_fake.bodies[1]["messages"][0]["content"])
    # Two calls on Sonnet 5.6 ($0.029 each), one on Haiku 5.5 ($0.00145), and the question.
    assert view["cost"]["usd"] == pytest.approx(0.05945 + QUESTION_USD, abs=1e-6)
    # The Owner sees the model that answered.
    assert view["model"] == "Sonnet 5.6"


@pytest.mark.parametrize(
    ("text", "body", "model", "effort"),
    [
        ("Hand it: hand over the reading", {}, "claude-haiku-5-5", "medium"),
        ("opus: hand over the reading", {}, "claude-opus-5-5", None),
        ("hand over the reading", {"model": "claude-sonnet-5-6"}, "claude-sonnet-5-6", "high"),
    ],
    ids=["routine", "named", "picked"],
)
def test_a_routine_or_named_tasks_subagent_runs_on_the_tasks_own_model(
    owner_on_fakes: TestClient,
    anthropic_fake: FakeAnthropic,
    text: str,
    body: dict[str, str],
    model: str,
    effort: str | None,
) -> None:
    view = _run(owner_on_fakes, text, **body)

    assert view["status"] == "done", view["failure"]
    assert [(sent["model"], _effort(sent)) for sent in anthropic_fake.bodies] == [
        (model, effort)
    ] * 3


def test_when_the_question_fails_the_request_runs_on_the_model_for_harder_requests(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    anthropic_fake.classifier_fails = True

    view = _run(owner_on_fakes)

    assert view["status"] == "done", view["failure"]
    assert view["model"] == "Sonnet 5.6"
    assert len(anthropic_fake.classifications) == 1
    assert view["cost"]["usd"] == pytest.approx(0.058)


def test_each_model_setting_takes_effect_on_the_next_task(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    _run(owner_on_fakes)
    owner_on_fakes.put(
        "/api/model",
        json={
            "provider": "anthropic",
            "routineModel": "claude-sonnet-5-6",
            "harderModel": "claude-opus-5-5",
        },
    )

    routine = _run(owner_on_fakes)
    anthropic_fake.verdict = "harder"
    harder = _run(owner_on_fakes)

    assert (routine["model"], harder["model"]) == ("Sonnet 5.6", "Opus 5.5")
    # The question goes to the routine model, whichever it is.
    assert [q["model"] for q in anthropic_fake.classifications] == [
        "claude-haiku-5-5",
        "claude-sonnet-5-6",
        "claude-sonnet-5-6",
    ]


@pytest.mark.parametrize(
    ("text", "model", "label", "effort"),
    [
        ("opus: what's 2 + 2?", "claude-opus-5-5", "Opus 5.5", None),
        ("Haiku:what's 2 + 2?", "claude-haiku-5-5", "Haiku 5.5", None),
        ("SONNET: what's 2 + 2?", "claude-sonnet-5-6", "Sonnet 5.6", "high"),
    ],
)
def test_a_message_naming_a_model_runs_on_it_without_the_question_or_the_prefix(
    owner_on_fakes: TestClient,
    anthropic_fake: FakeAnthropic,
    text: str,
    model: str,
    label: str,
    effort: str | None,
) -> None:
    view = _run(owner_on_fakes, text)

    assert view["status"] == "done", view["failure"]
    assert view["model"] == label
    assert view["text"] == "what's 2 + 2?"
    assert anthropic_fake.classifications == []
    assert {body["model"] for body in anthropic_fake.bodies} == {model}
    assert {_effort(body) for body in anthropic_fake.bodies} == {effort}
    assert _text(anthropic_fake.bodies[0]["messages"][0]["content"]) == "what's 2 + 2?"


def test_with_one_model_for_both_the_question_isnt_asked(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    owner_on_fakes.put(
        "/api/model",
        json={
            "provider": "anthropic",
            "routineModel": "claude-sonnet-5-6",
            "harderModel": "claude-sonnet-5-6",
        },
    )

    view = _run(owner_on_fakes)

    assert view["model"] == "Sonnet 5.6"
    assert anthropic_fake.classifications == []
    assert {_effort(body) for body in anthropic_fake.bodies} == {"medium"}


def _effort(body: dict[str, Any]) -> str | None:
    config: dict[str, Any] = body.get("output_config") or {}
    return config.get("effort")


def _text(content: Any) -> str:
    return content if isinstance(content, str) else " ".join(b.get("text", "") for b in content)


def test_the_pickers_choice_runs_the_task_on_it_and_its_conversation_remembers_it(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    first = _run(owner_on_fakes, "What's the weather like?", model="claude-opus-5-5")
    conversation = first["conversationId"]

    assert first["model"] == "Opus 5.5"
    assert anthropic_fake.classifications == []
    remembered = owner_on_fakes.get(f"/api/conversations/{conversation}").json()
    assert remembered["model"] == "claude-opus-5-5"

    # A prefix wins over the picker, and isn't remembered.
    second = _run(
        owner_on_fakes, "haiku: and tomorrow?", conversation=conversation, model="claude-opus-5-5"
    )
    assert second["model"] == "Haiku 5.5"
    assert owner_on_fakes.get(f"/api/conversations/{conversation}").json()["model"] == (
        "claude-opus-5-5"
    )

    # Back to Auto: the question decides again.
    third = _run(owner_on_fakes, "And the day after?", conversation=conversation, model="auto")
    assert third["model"] == "Haiku 5.5"
    assert len(anthropic_fake.classifications) == 1
    assert owner_on_fakes.get(f"/api/conversations/{conversation}").json()["model"] == "auto"


def test_a_new_conversation_starts_on_auto(owner_on_fakes: TestClient) -> None:
    view = _run(owner_on_fakes)

    remembered = owner_on_fakes.get(f"/api/conversations/{view['conversationId']}")

    assert remembered.status_code == 200
    assert remembered.json()["model"] == "auto"


def test_the_picker_offers_only_claudes_models(owner_on_fakes: TestClient) -> None:
    refused = owner_on_fakes.post("/api/tasks", json={"text": "Hi", "model": "gpt-5"})

    assert refused.status_code == 400
    assert refused.json()["detail"] == (
        "qbot's Claude model is claude-haiku-5-5, claude-sonnet-5-6 or claude-opus-5-5."
    )


def test_a_scheduled_task_runs_on_the_routine_model_without_the_question(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    app: Any = owner_on_fakes.app
    clock: FakeClock = app.state.clock
    anthropic_fake.verdict = "harder"
    made = owner_on_fakes.post(
        "/api/schedules",
        json={"text": "Plan my week", "rule": {"kind": "daily", "time": "08:00"}},
    )
    assert made.status_code == 201, made.text

    clock.advance(timedelta(days=1))
    assert owner_on_fakes.portal is not None
    owner_on_fakes.portal.call(app.state.timer.tick)
    [task] = owner_on_fakes.get("/api/tasks").json()
    view = _ended(owner_on_fakes, task["id"])

    assert view["status"] == "done", view["failure"]
    assert view["model"] == "Haiku 5.5"
    assert anthropic_fake.classifications == []


def _scheduled_run(client: TestClient, **fields: Any) -> dict[str, Any]:
    """A daily Schedule's next run, ended."""
    app: Any = client.app
    made = client.post(
        "/api/schedules",
        json={"text": "My digest", "rule": {"kind": "daily", "time": "08:00"}} | fields,
    )
    assert made.status_code == 201, made.text
    app.state.clock.advance(timedelta(days=1))
    assert client.portal is not None
    client.portal.call(app.state.timer.tick)
    return _ended(client, client.get("/api/tasks").json()[-1]["id"])


def test_a_schedule_runs_on_the_model_the_owner_picked_for_it(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    view = _scheduled_run(owner_on_fakes, model="claude-sonnet-5-6")

    assert view["status"] == "done", view["failure"]
    assert view["model"] == "Sonnet 5.6"
    assert anthropic_fake.bodies[-1]["model"] == "claude-sonnet-5-6"
    assert anthropic_fake.classifications == []


def test_a_task_over_its_budget_stops_with_a_clear_line(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    owner_on_fakes.put("/api/model", json={"provider": "anthropic", "taskBudgetUsd": 0.05})

    view = _run(owner_on_fakes, "sonnet: Plan my year, and keep going until it's perfect")

    assert view["status"] == "failed"
    assert view["failure"] == (
        "qbot stopped this Task at its $0.05 budget, after spending about $0.06. Raise the Task "
        "budget in Settings → Model, or ask for less at once."
    )
    # The first call cost $0.029, the second took it to $0.058; the third never reached Claude.
    assert len(anthropic_fake.bodies) == 2
    assert view["cost"]["usd"] == pytest.approx(0.058)


def _spent_before(client: TestClient, usd: float, started_at: str) -> None:
    """A Task the Owner asked earlier, which cost `usd`."""
    app: Any = client.app
    database: Database = app.state.database
    cost = {
        "usd": usd,
        "inputTokens": 1,
        "outputTokens": 1,
        "cacheWriteTokens": 0,
        "cacheReadTokens": 0,
    }
    with database.connect() as db:
        db.execute(
            "INSERT INTO tasks (id, text, status, started_at, ended_at, answer, cost) "
            "VALUES (?, 'Earlier', 'done', ?, ?, 'Done.', ?)",
            (f"earlier-{started_at}", started_at, started_at, json.dumps(cost)),
        )


def test_once_this_months_spend_reaches_the_limit_a_new_claude_task_ends_at_once(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
    _spent_before(owner_on_fakes, 6.0, "2026-12-01T00:00:00+00:00")
    _spent_before(owner_on_fakes, 4.0237, "2026-12-18T12:00:00+00:00")
    # Last month's doesn't count.
    _spent_before(owner_on_fakes, 50.0, "2026-11-30T23:59:59+00:00")

    view = _run(owner_on_fakes)

    assert view["status"] == "failed"
    assert view["failure"] == (
        "qbot has spent $10.02 of its $10 monthly limit for Claude. Raise the limit in "
        "Settings → Model, or wait until 1 January."
    )
    assert anthropic_fake.bodies == []
    assert anthropic_fake.classifications == []
    assert view["cost"] is None
    assert owner_on_fakes.get("/api/model").json()["monthSpentUsd"] == pytest.approx(10.0237)


def test_the_month_starts_on_the_1st_in_the_owners_time_zone(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 30 November 23:00 in UTC is 1 December 01:00 in Jerusalem: this month's, there.
    _spent_before(owner_on_fakes, 10.0, "2026-11-30T23:00:00+00:00")

    monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
    assert _run(owner_on_fakes)["status"] == "done"
    monkeypatch.setenv("QBOT_TIME_ZONE", "Asia/Jerusalem")
    view = _run(owner_on_fakes)

    assert view["status"] == "failed"
    assert view["failure"].startswith("qbot has spent $10.00 of its $10 monthly limit for Claude.")
    owner_on_fakes.put("/api/model", json={"provider": "anthropic", "monthlyLimitUsd": 20})
    assert _run(owner_on_fakes)["status"] == "done"


def test_a_task_stops_at_what_is_left_of_the_month_naming_the_monthly_limit(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
    owner_on_fakes.put("/api/model", json={"provider": "anthropic", "monthlyLimitUsd": 1})
    # $0.95 spent leaves $0.05 of the month, under the Task's own $1.
    _spent_before(owner_on_fakes, 0.95, "2026-12-10T08:00:00+00:00")

    view = _run(owner_on_fakes, "sonnet: Plan my year, and keep going until it's perfect")

    assert view["status"] == "failed"
    assert view["failure"] == (
        "qbot stopped this Task at its $1 monthly limit for Claude, after this Task spent about "
        "$0.06. Raise the limit in Settings → Model, or wait until 1 January."
    )
    assert len(anthropic_fake.bodies) == 2


def test_ollama_tasks_neither_count_nor_stop_at_the_monthly_limit(
    owner_on_fakes: TestClient, ollama_fake: FakeOllama, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QBOT_TIME_ZONE", "UTC")
    _spent_before(owner_on_fakes, 10.0, "2026-12-10T08:00:00+00:00")
    owner_on_fakes.put(
        "/api/model",
        json={
            "provider": "ollama",
            "ollamaUrl": "http://127.0.0.1:11434",
            "ollamaModel": "qwen3:8b",
        },
    )

    view = _run(owner_on_fakes)

    assert view["status"] == "done", view["failure"]
    assert owner_on_fakes.get("/api/model").json()["monthSpentUsd"] == 10


@pytest.mark.parametrize(
    "body", [{"text": "opus: what's 2 + 2?"}, {"text": "what's 2 + 2?", "model": "claude-opus-5-5"}]
)
def test_on_ollama_a_claude_model_named_for_a_request_is_refused(
    owner_on_fakes: TestClient, ollama_fake: FakeOllama, body: dict[str, Any]
) -> None:
    owner_on_fakes.put(
        "/api/model",
        json={
            "provider": "ollama",
            "ollamaUrl": "http://127.0.0.1:11434",
            "ollamaModel": "qwen3:8b",
        },
    )

    view = _run(owner_on_fakes, **body)

    assert view["status"] == "failed"
    assert view["failure"] == (
        "qbot runs on Ollama now. Switch to Claude in Settings → Model to pick a Claude model."
    )
    assert ollama_fake.chats == []


def test_on_ollama_a_schedule_with_a_claude_model_runs_on_the_local_one(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    owner_on_fakes.put(
        "/api/model",
        json={
            "provider": "ollama",
            "ollamaUrl": "http://127.0.0.1:11434",
            "ollamaModel": "qwen3:8b",
        },
    )

    view = _scheduled_run(owner_on_fakes, model="claude-sonnet-5-6")

    assert view["status"] == "done", view["failure"]
    assert view["model"] == "qwen3:8b on Ollama"
    assert anthropic_fake.bodies == []
    assert owner_on_fakes.get("/api/schedules").json()["models"] == []


def test_a_task_on_ollama_runs_on_the_local_model_with_its_context_size(
    owner_on_fakes: TestClient, ollama_fake: FakeOllama, anthropic_fake: FakeAnthropic
) -> None:
    owner_on_fakes.put(
        "/api/model",
        json={
            "provider": "ollama",
            "ollamaUrl": "http://127.0.0.1:11434",
            "ollamaModel": "qwen3:8b",
        },
    )

    view = _run(owner_on_fakes)

    assert view["status"] == "done", view["failure"]
    assert view["answer"] == fake_ollama.ANSWER
    assert view["model"] == "qwen3:8b on Ollama"
    assert view["cost"] == {
        "usd": 0,
        "inputTokens": 240,
        "outputTokens": 60,
        "cacheWriteTokens": 0,
        "cacheReadTokens": 0,
    }
    assert anthropic_fake.bodies == []
    assert anthropic_fake.classifications == []
    assert [chat["model"] for chat in ollama_fake.chats] == ["qwen3:8b"] * 2
    # qwen3:8b reads 40,960 tokens; qbot caps a local model at 32,768.
    assert {chat["options"]["num_ctx"] for chat in ollama_fake.chats} == {32_768}

    # And back to Claude for the next Task.
    owner_on_fakes.put("/api/model", json={"provider": "anthropic"})
    assert _run(owner_on_fakes)["model"] == "Haiku 5.5"
    assert len(anthropic_fake.bodies) == 2


def test_a_task_on_ollama_fails_in_words_when_ollama_isnt_running(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with local_client(settings, ollama_transport=httpx.MockTransport(down)) as client:
        register_owner(client, authenticator)
        client.put(
            "/api/model",
            json={
                "provider": "ollama",
                "ollamaUrl": "http://127.0.0.1:11434",
                "ollamaModel": "qwen3:8b",
            },
        )
        view = _run(client)

    assert view["status"] == "failed"
    assert view["failure"] == (
        "Ollama isn't answering at http://127.0.0.1:11434. Start it (`ollama serve`), or check "
        "the address."
    )


@pytest.mark.parametrize(
    ("model", "words"),
    [
        (
            "mistral",
            "Ollama doesn't have mistral any more: pull it with `ollama pull mistral`, or pick "
            "another in Settings → Model.",
        ),
        (
            "llama3.2:latest",
            "llama3.2:latest can't use tools, which qbot's Tasks need. Pick another in "
            "Settings → Model.",
        ),
    ],
)
def test_a_task_on_a_local_model_that_cant_run_fails_in_words(
    owner_on_fakes: TestClient, model: str, words: str
) -> None:
    owner_on_fakes.put(
        "/api/model",
        json={"provider": "ollama", "ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": model},
    )

    view = _run(owner_on_fakes)

    assert view["status"] == "failed"
    assert view["failure"] == words
    assert view["cost"] is None


def test_a_local_model_summarises_before_it_outgrows_its_context() -> None:
    request = TaskRequest(
        task_id="t",
        thread_id="t",
        text="Hi",
        system_prompt="You are qbot.",
        model=ModelChoice(provider="ollama", name="qwen3:8b", context_tokens=32_768),
        key="task-key",
    )

    model = gateway_model(request)

    # deepagents can't learn the context size from Ollama: the profile says it, less a quarter
    # kept for the answer, and deepagents summarises at a fraction of it.
    assert model.profile == {"max_input_tokens": 24_576, "max_output_tokens": 8_192}
    assert compute_summarization_defaults(model)["trigger"] == ("fraction", 0.85)


@pytest.mark.parametrize("name", CLAUDE_MODEL_IDS)
def test_a_claude_model_summarises_at_its_own_context_size(name: str) -> None:
    """A model the pinned langchain-anthropic doesn't know needs its profile from qbot
    (`qbot.agent.model.NEWER_CLAUDE_PROFILES`), or deepagents falls back to a far smaller one."""
    model = gateway_model(
        TaskRequest(
            task_id="t",
            thread_id="t",
            text="Hi",
            system_prompt="You are qbot.",
            model=ModelChoice(provider="anthropic", name=name),
            key="task-key",
        )
    )

    assert model.profile is not None
    assert model.profile.get("max_input_tokens") == 1_000_000
    assert compute_summarization_defaults(model)["trigger"] == ("fraction", 0.85)


def test_a_resumed_task_runs_on_the_model_it_started_on(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    """A switch while a Task is under way takes effect on the next Task, not on the rest of that
    one: its resumed run (after the agent died) is on the model it started on."""
    database = Database(settings.db_path)

    class SwitchingMidTask(Script):
        async def turn(self, messages: list[BaseMessage]) -> AIMessage:
            if self.calls == 0:  # While the Task's first run is under way.
                async with database.transaction() as db:
                    model_settings.save(
                        db,
                        replace(
                            model_settings.load(db),
                            routine_model="claude-sonnet-5-6",
                            harder_model="claude-opus-5-5",
                        ),
                    )
            return await super().turn(messages)

    script = SwitchingMidTask(plan_call("p1", ("Look", "in_progress")), "Done.", die_at=(2,))
    agents: list[DyingAgent] = []

    def runner(gateway: Gateway) -> DyingAgent:
        agents.append(DyingAgent(gateway, script))
        return agents[0]

    with local_client(settings, agent_runner=runner) as client:
        app: Any = client.app
        app.state.tasks.agent.retry_every = 0.02
        register_owner(client, authenticator)
        view = _run(client, "Plan my Lisbon trip")
        later = _run(client, "And now?")

    first, resumed, next_task = agents[0].requests
    assert resumed.resume
    # No API key saved: the routing question fails, so each runs on the harder model.
    assert first.model.name == resumed.model.name == "claude-sonnet-5-6"
    assert _subagents(first) == _subagents(resumed) == "claude-haiku-5-5"
    assert view["model"] == "Sonnet 5.6"
    assert _subagents(next_task) == "claude-sonnet-5-6"
    assert next_task.model.name == "claude-opus-5-5"
    assert later["model"] == "Opus 5.5"


def test_a_task_kept_before_subagents_had_a_model_still_loads_on_one_model() -> None:
    kept = (
        '{"choice":{"provider":"anthropic","name":"claude-sonnet-5-6","context_tokens":null,'
        '"effort":"high"},"label":"Sonnet 5.6","budget_usd":1.0,"ollama_base":null}'
    )

    model = load_task_model(kept)

    assert (model.choice.name, model.subagent_model) == ("claude-sonnet-5-6", None)


def _subagents(request: TaskRequest) -> str | None:
    return request.subagent_model.name if request.subagent_model is not None else None
