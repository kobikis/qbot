"""The gateway's model calls per provider: Claude's metered against the Task's budget, Ollama's
forwarded to the address the app gave the Task, for its own model only."""

import json
from typing import Any

import httpx
from fastapi.testclient import TestClient

from qbot.agent.protocol import ModelChoice
from qbot.gateway import Gateway
from qbot.settings import Settings
from support.fake_ollama import FakeOllama
from support.fakes import MemorySecretStore
from support.gateway import agent_client, make_gateway, open_task

OWNER_KEY = "sk-ant-api03-owner"
QWEN = ModelChoice(provider="ollama", name="qwen3:8b", context_tokens=32_768)


def _store() -> MemorySecretStore:
    store = MemorySecretStore()
    store.write("anthropic-api-key", OWNER_KEY)
    return store


def _message_call(model: str = "claude-sonnet-5-6", **extra: object) -> dict[str, object]:
    return {
        "model": model,
        "max_tokens": 10,
        "messages": [{"role": "user", "content": "Hi"}],
        **extra,
    }


def _sse(kind: str, data: dict[str, object]) -> str:
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"


def test_a_streamed_claude_answer_is_counted_and_priced(settings: Settings) -> None:
    usage = {"input_tokens": 1000, "cache_read_input_tokens": 10_000, "output_tokens": 1}
    events = (
        _sse("message_start", {"message": {"usage": usage}})
        + _sse("message_delta", {"usage": {"output_tokens": 200}})
        + _sse("message_stop", {})
    ).encode()

    def anthropic(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=events, headers={"content-type": "text/event-stream"})

    gateway = make_gateway(settings, _store(), upstream=anthropic)
    grant = open_task(gateway)
    with agent_client(gateway, grant) as client:
        response = client.post("/anthropic/v1/messages", json=_message_call(stream=True))

    assert response.content == events
    assert (grant.usage.input_tokens, grant.usage.output_tokens) == (1000, 200)
    assert grant.usage.cache_read_tokens == 10_000
    # Sonnet 5.6: 1,000 x $2 + 200 x $10 + 10,000 x $0.10, a million each.
    assert abs(grant.usage.usd - 0.005) < 1e-9


def test_a_harder_task_may_also_call_its_subagents_model_each_at_its_own_price(
    settings: Settings,
) -> None:
    forwarded: list[str] = []

    def anthropic(request: httpx.Request) -> httpx.Response:
        forwarded.append(json.loads(request.content)["model"])
        return httpx.Response(200, json={"usage": {"input_tokens": 10_000, "output_tokens": 0}})

    gateway = make_gateway(settings, _store(), upstream=anthropic)
    grant = gateway.open(
        "task-1",
        "thread-1",
        ModelChoice(provider="anthropic", name="claude-sonnet-5-6"),
        subagent_model=ModelChoice(provider="anthropic", name="claude-haiku-5-5"),
        budget_usd=0.021,
    )
    with agent_client(gateway, grant) as client:
        third = client.post("/anthropic/v1/messages", json=_message_call("claude-opus-5-5"))
        main = client.post("/anthropic/v1/messages", json=_message_call("claude-sonnet-5-6"))
        # 10,000 in: $0.02 on Sonnet 5.6.
        after_main = grant.usage.usd
        subagent = client.post("/anthropic/v1/messages", json=_message_call("claude-haiku-5-5"))
        # And $0.001 on Haiku 5.5, which spends the rest of the one budget.
        after_subagent = grant.usage.usd
        spent = client.post("/anthropic/v1/messages", json=_message_call("claude-haiku-5-5"))

    assert third.status_code == 403
    assert third.json() == {
        "detail": "This Task runs on claude-sonnet-5-6 and claude-haiku-5-5 only."
    }
    assert (main.status_code, subagent.status_code) == (200, 200)
    assert abs(after_main - 0.02) < 1e-9
    assert abs(after_subagent - 0.021) < 1e-9
    assert spent.status_code == 402
    assert forwarded == ["claude-sonnet-5-6", "claude-haiku-5-5"]


def test_once_the_budget_is_spent_claude_isnt_called_again(settings: Settings) -> None:
    calls: list[httpx.Request] = []

    def anthropic(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        body = {"usage": {"input_tokens": 30_000, "output_tokens": 0}}
        return httpx.Response(200, json=body)

    gateway = make_gateway(settings, _store(), upstream=anthropic)
    grant = gateway.open(
        "task-1",
        "thread-1",
        ModelChoice(provider="anthropic", name="claude-sonnet-5-6"),
        budget_usd=0.05,
    )
    with agent_client(gateway, grant) as client:
        first = client.post("/anthropic/v1/messages", json=_message_call())
        refused = client.post("/anthropic/v1/messages", json=_message_call())

    assert first.status_code == 200
    assert refused.status_code == 402
    assert refused.json() == {
        "detail": "This Task has spent its $0.05 budget. Stop and answer with what you have."
    }
    assert len(calls) == 1
    assert grant.budget_stopped is True


def test_a_budget_set_by_the_monthly_limit_says_so_when_it_is_spent(settings: Settings) -> None:
    def anthropic(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"usage": {"input_tokens": 30_000, "output_tokens": 0}})

    gateway = make_gateway(settings, _store(), upstream=anthropic)
    # $0.05 left of a $10 month, under the Task's own $1.
    grant = gateway.open(
        "task-1",
        "thread-1",
        ModelChoice(provider="anthropic", name="claude-sonnet-5-6"),
        budget_usd=0.05,
        monthly_limit_usd=10,
    )
    with agent_client(gateway, grant) as client:
        first = client.post("/anthropic/v1/messages", json=_message_call())
        refused = client.post("/anthropic/v1/messages", json=_message_call())

    assert first.status_code == 200
    assert refused.status_code == 402
    assert refused.json() == {
        "detail": "qbot has reached its $10 monthly limit for Claude. Stop and answer with what "
        "you have."
    }
    assert grant.budget_stopped is True


def _ollama_gateway(settings: Settings, fake: FakeOllama) -> Gateway:
    return make_gateway(settings, _store(), ollama=httpx.ASGITransport(fake.app))


def _chat(client: TestClient, model: str = "qwen3:8b") -> Any:
    return client.post(
        "/ollama/api/chat",
        json={"model": model, "messages": [{"role": "user", "content": "Hi"}], "stream": True},
    )


def test_a_task_on_ollama_reaches_ollama_for_its_own_model_and_is_counted(
    settings: Settings,
) -> None:
    fake = FakeOllama()
    gateway = _ollama_gateway(settings, fake)
    grant = gateway.open("task-1", "thread-1", QWEN, ollama_base="http://127.0.0.1:11434")
    with agent_client(gateway, grant) as client:
        answer = _chat(client)
        other = _chat(client, "llama3.2:latest")
        cloud = _chat(client, "gpt-oss:120b-cloud")
        claude = client.post("/anthropic/v1/messages", json=_message_call())

    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("application/x-ndjson")
    assert [json.loads(line)["done"] for line in answer.text.splitlines()] == [False, True]
    assert (grant.usage.input_tokens, grant.usage.output_tokens, grant.usage.usd) == (120, 30, 0)
    assert other.status_code == 403
    assert other.json() == {"detail": "This Task runs on qwen3:8b only."}
    assert cloud.status_code == 403
    assert claude.status_code == 403
    assert claude.json() == {"detail": "This Task runs on Ollama, not Claude."}
    assert [chat["model"] for chat in fake.chats] == ["qwen3:8b"]


def test_a_task_on_claude_cant_reach_ollama(settings: Settings) -> None:
    fake = FakeOllama()
    gateway = _ollama_gateway(settings, fake)
    with agent_client(gateway, open_task(gateway)) as client:
        response = _chat(client)
        tags = client.get("/ollama/api/tags")

    assert response.status_code == 403
    assert response.json() == {"detail": "This Task runs on Claude, not Ollama."}
    assert tags.status_code == 404
    assert fake.chats == []


def test_when_ollama_isnt_running_the_agent_is_told_so(settings: Settings) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    gateway = make_gateway(settings, _store(), ollama=httpx.MockTransport(down))
    grant = gateway.open("task-1", "thread-1", QWEN, ollama_base="http://127.0.0.1:11434")
    with agent_client(gateway, grant) as client:
        response = _chat(client)

    assert response.status_code == 502
    assert response.json()["detail"].startswith("Ollama isn't answering at http://127.0.0.1:11434.")
