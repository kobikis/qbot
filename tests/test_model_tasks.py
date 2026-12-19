"""Tasks on the model Settings → Model names: the agent's real Claude and Ollama clients,
in-process, call the gateway (no socket), which forwards to fake Anthropic and Ollama servers,
counts what each call used, and stops a Task at its budget."""

import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from deepagents.middleware.summarization import compute_summarization_defaults
from fastapi.testclient import TestClient

from qbot.agent.model import gateway_model
from qbot.agent.protocol import ModelChoice, TaskRequest
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.settings import Settings
from qbot.tasks.runner import InProcessAgentRunner, through_gateway
from support import fake_anthropic, fake_ollama
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.fake_anthropic import FakeAnthropic
from support.fake_ollama import FakeOllama
from support.fakes import MemorySecretStore

OWNER_KEY = "sk-ant-api03-the-owners-key"


@pytest.fixture
def anthropic_fake() -> FakeAnthropic:
    # 12,000 tokens in and 500 out on Sonnet 5.5 ($2 and $10 a million): $0.029 a call.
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


def _run(client: TestClient, text: str = "Does the gateway work?") -> dict[str, Any]:
    task = client.post("/api/tasks", json={"text": text}).json()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        view = client.get(f"/api/tasks/{task['id']}").json()
        if view["status"] != "working":
            return view
        time.sleep(0.02)
    raise AssertionError("The Task didn't end.")


def test_a_task_on_claude_shows_its_model_and_what_it_cost(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    view = _run(owner_on_fakes)

    assert view["status"] == "done", view["failure"]
    assert view["answer"] == fake_anthropic.ANSWER
    assert view["model"] == "Sonnet 5.5"
    # Two calls (the Plan, then the answer), each 12,000 in and 500 out: 2 x $0.029.
    assert view["cost"] == {
        "usd": pytest.approx(0.058),
        "inputTokens": 24_000,
        "outputTokens": 1_000,
        "cacheWriteTokens": 0,
        "cacheReadTokens": 0,
    }
    assert [body["model"] for body in anthropic_fake.bodies] == ["claude-sonnet-5-5"] * 2


def test_switching_the_claude_model_takes_effect_on_the_next_task(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    _run(owner_on_fakes)
    owner_on_fakes.put(
        "/api/model", json={"provider": "anthropic", "claudeModel": "claude-haiku-5-5"}
    )

    view = _run(owner_on_fakes)

    assert view["model"] == "Haiku 5.5"
    assert [body["model"] for body in anthropic_fake.bodies[2:]] == ["claude-haiku-5-5"] * 2
    # Haiku 5.5 is $0.10 in and $0.50 out a million: 2 x (0.0012 + 0.00025).
    assert view["cost"]["usd"] == pytest.approx(0.0029)


def test_a_task_over_its_budget_stops_with_a_clear_line(
    owner_on_fakes: TestClient, anthropic_fake: FakeAnthropic
) -> None:
    owner_on_fakes.put("/api/model", json={"provider": "anthropic", "taskBudgetUsd": 0.05})

    view = _run(owner_on_fakes, "Plan my year, and keep going until it's perfect")

    assert view["status"] == "failed"
    assert view["failure"] == (
        "qbot stopped this Task at its $0.05 budget, after spending about $0.06. Raise the Task "
        "budget in Settings → Model, or ask for less at once."
    )
    # The first call cost $0.029, the second took it to $0.058; the third never reached Claude.
    assert len(anthropic_fake.bodies) == 2
    assert view["cost"]["usd"] == pytest.approx(0.058)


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
    assert [chat["model"] for chat in ollama_fake.chats] == ["qwen3:8b"] * 2
    # qwen3:8b reads 40,960 tokens; qbot caps a local model at 32,768.
    assert {chat["options"]["num_ctx"] for chat in ollama_fake.chats} == {32_768}

    # And back to Claude for the next Task.
    owner_on_fakes.put("/api/model", json={"provider": "anthropic"})
    assert _run(owner_on_fakes)["model"] == "Sonnet 5.5"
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
