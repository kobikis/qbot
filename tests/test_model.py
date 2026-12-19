"""Settings → Model: Claude (API key, model, per-Task budget) or Ollama (address, model), and the
checks: one minimal request to Claude, Ollama's model list. Fake Anthropic and Ollama only."""

import threading
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from qbot.db import Database
from qbot.gateway.anthropic import AnthropicUpstream
from qbot.settings import Settings
from support.authenticator import SoftAuthenticator
from support.clients import local_client, register_owner
from support.fake_anthropic import FakeAnthropic
from support.fake_ollama import FakeOllama
from support.fakes import MemorySecretStore

KEY = "sk-ant-api03-a-key-that-works"


@pytest.fixture
def fake_anthropic() -> FakeAnthropic:
    return FakeAnthropic()


@pytest.fixture
def fake_ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def model_owner(
    settings: Settings,
    secret_store: MemorySecretStore,
    authenticator: SoftAuthenticator,
    fake_anthropic: FakeAnthropic,
    fake_ollama: FakeOllama,
) -> Iterator[TestClient]:
    with local_client(
        settings,
        secret_store=secret_store,
        anthropic=AnthropicUpstream(transport=httpx.ASGITransport(fake_anthropic.app)),
        ollama_transport=httpx.ASGITransport(fake_ollama.app),
    ) as client:
        register_owner(client, authenticator)
        yield client


def _put(client: TestClient, **body: Any) -> Any:
    return client.put("/api/model", json=body)


def test_the_model_starts_as_claude_sonnet_with_a_one_dollar_budget(model_owner: TestClient):
    model = model_owner.get("/api/model").json()

    assert model["provider"] == "anthropic"
    assert model["claudeModel"] == "claude-sonnet-5-5"
    assert model["taskBudgetUsd"] == 1
    assert model["ollamaUrl"] == "http://127.0.0.1:11434"
    assert model["ollamaModel"] is None
    assert model["keySaved"] is False
    assert model["keyCheck"] is None
    assert [m["id"] for m in model["claudeModels"]] == [
        "claude-sonnet-5-5",
        "claude-opus-5-5",
        "claude-haiku-5-5",
    ]
    assert model["claudeModels"][0] == {
        "id": "claude-sonnet-5-5",
        "label": "Sonnet 5.5",
        "note": "Balanced: good answers at a moderate cost",
    }
    assert model["budgetBounds"] == {"min": 0.05, "max": 20, "default": 1}


def test_saving_claude_keeps_the_model_and_budget(model_owner: TestClient) -> None:
    saved = _put(
        model_owner, provider="anthropic", claudeModel="claude-haiku-5-5", taskBudgetUsd=2.5
    )

    assert saved.status_code == 200, saved.text
    assert saved.json()["claudeModel"] == "claude-haiku-5-5"
    assert model_owner.get("/api/model").json()["taskBudgetUsd"] == 2.5


@pytest.mark.parametrize(
    ("body", "words"),
    [
        ({"taskBudgetUsd": 0.01}, "The Task budget is from $0.05 to $20."),
        ({"taskBudgetUsd": 21}, "The Task budget is from $0.05 to $20."),
        ({"taskBudgetUsd": 1.234}, "The Task budget is in whole cents, like 1 or 2.50."),
        (
            {"claudeModel": "claude-3-opus"},
            "qbot's Claude model is claude-sonnet-5-5, claude-opus-5-5 or claude-haiku-5-5.",
        ),
    ],
)
def test_a_wrong_claude_setting_is_refused_in_words(
    model_owner: TestClient, body: dict[str, Any], words: str
) -> None:
    refused = _put(model_owner, provider="anthropic", **body)

    assert refused.status_code == 400
    assert refused.json()["detail"] == words
    assert model_owner.get("/api/model").json()["taskBudgetUsd"] == 1


def test_saving_ollama_keeps_its_address_and_model(model_owner: TestClient) -> None:
    saved = _put(
        model_owner,
        provider="ollama",
        ollamaUrl=" http://localhost:11500/ ",
        ollamaModel="qwen3:8b",
    )

    assert saved.status_code == 200, saved.text
    model = model_owner.get("/api/model").json()
    assert model["provider"] == "ollama"
    assert model["ollamaUrl"] == "http://localhost:11500"
    assert model["ollamaModel"] == "qwen3:8b"
    # Claude's settings stay as they were, for switching back.
    assert model["claudeModel"] == "claude-sonnet-5-5"


@pytest.mark.parametrize(
    ("body", "words"),
    [
        (
            {"ollamaUrl": "http://192.168.1.5:11434", "ollamaModel": "qwen3:8b"},
            "Ollama's address must be on this Mac: http on 127.0.0.1, localhost or [::1], "
            "like http://127.0.0.1:11434.",
        ),
        (
            {"ollamaUrl": "https://127.0.0.1:11434", "ollamaModel": "qwen3:8b"},
            "Ollama's address must be on this Mac: http on 127.0.0.1, localhost or [::1], "
            "like http://127.0.0.1:11434.",
        ),
        (
            {"ollamaUrl": "http://127.0.0.1:11434/api", "ollamaModel": "qwen3:8b"},
            "Ollama's address must be on this Mac: http on 127.0.0.1, localhost or [::1], "
            "like http://127.0.0.1:11434.",
        ),
        (
            {"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "gpt-oss:120b-cloud"},
            "That's one of Ollama's cloud models, which sends what it reads to ollama.com. "
            "Pick a model that runs on this Mac.",
        ),
        (
            {"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "no spaces please"},
            "The local model is a model name as Ollama lists it, like llama3.2 or qwen3:8b.",
        ),
        (
            {"ollamaUrl": "http://127.0.0.1:11434"},
            "Pick a local model first: Check Ollama lists the ones it has.",
        ),
    ],
)
def test_a_wrong_ollama_setting_is_refused_in_words(
    model_owner: TestClient, body: dict[str, Any], words: str
) -> None:
    refused = _put(model_owner, provider="ollama", **body)

    assert refused.status_code == 400
    assert refused.json()["detail"] == words
    assert model_owner.get("/api/model").json()["provider"] == "anthropic"


# --- The API key ---


def test_the_api_key_goes_to_the_keychain_and_is_never_sent_back(
    model_owner: TestClient, secret_store: MemorySecretStore
) -> None:
    saved = model_owner.put("/api/model/key", json={"apiKey": f"  {KEY}\n"})

    assert saved.status_code == 200, saved.text
    assert secret_store.read("anthropic-api-key") == KEY
    assert saved.json()["keySaved"] is True
    assert KEY not in model_owner.get("/api/model").text
    # It is listed with the other secrets, by name.
    assert [s["name"] for s in model_owner.get("/api/secrets").json()] == ["anthropic-api-key"]

    removed = model_owner.delete("/api/model/key")
    assert removed.status_code == 200
    assert removed.json()["keySaved"] is False
    assert secret_store.read("anthropic-api-key") is None
    assert model_owner.get("/api/secrets").json() == []


@pytest.mark.parametrize(
    ("value", "words"),
    [
        (
            "sk-ant-oat01-a-subscription-token",
            "That's a Claude subscription token, not an Anthropic API key. Make an API key in "
            "the Claude Console.",
        ),
        (
            "not-a-key",
            "That isn't an Anthropic API key (they start sk-ant-). Make one in the Claude Console.",
        ),
        ("", "Paste an Anthropic API key first."),
    ],
)
def test_something_other_than_an_api_key_is_refused_without_repeating_it(
    model_owner: TestClient, secret_store: MemorySecretStore, value: str, words: str
) -> None:
    refused = model_owner.put("/api/model/key", json={"apiKey": value})

    assert refused.status_code == 400
    assert refused.json()["detail"] == words
    assert secret_store.read("anthropic-api-key") is None


def test_check_sends_claude_one_minimal_request_on_its_cheapest_model(
    model_owner: TestClient, fake_anthropic: FakeAnthropic
) -> None:
    checked = model_owner.post("/api/model/check", json={"apiKey": KEY})

    assert checked.status_code == 200, checked.text
    assert checked.json() == {"works": True, "message": "Claude took the API key."}
    [body] = fake_anthropic.bodies
    assert body["model"] == "claude-haiku-5-5"
    assert body["max_tokens"] == 1
    assert fake_anthropic.keys == [KEY]
    # A pasted key that was checked isn't saved by the check.
    assert model_owner.get("/api/model").json()["keySaved"] is False


def test_check_with_nothing_pasted_checks_the_saved_key_and_remembers_the_result(
    model_owner: TestClient, fake_anthropic: FakeAnthropic
) -> None:
    model_owner.put("/api/model/key", json={"apiKey": KEY})

    checked = model_owner.post("/api/model/check", json={})

    assert checked.json() == {"works": True, "message": "Claude took the API key."}
    assert fake_anthropic.keys == [KEY]
    assert model_owner.get("/api/model").json()["keyCheck"] == {
        "works": True,
        "at": "2026-12-19T09:00:00+00:00",
    }


def test_check_says_when_claude_refuses_the_key(
    model_owner: TestClient, fake_anthropic: FakeAnthropic
) -> None:
    checked = model_owner.post("/api/model/check", json={"apiKey": "sk-ant-api03-refused"})

    assert checked.json() == {
        "works": False,
        "message": "Claude refused the API key: it's wrong or revoked. Make a new one in the "
        "Claude Console.",
    }


def test_check_says_when_the_credit_ran_out(model_owner: TestClient) -> None:
    checked = model_owner.post("/api/model/check", json={"apiKey": "sk-ant-api03-no-credit"})

    assert checked.json()["works"] is False
    assert checked.json()["message"].startswith("Claude says the credit ran out: Your credit")


def test_check_without_a_key_says_to_paste_one(model_owner: TestClient) -> None:
    checked = model_owner.post("/api/model/check", json={})

    assert checked.status_code == 400
    assert checked.json()["detail"] == "Paste an Anthropic API key first."


def test_check_says_when_claude_cant_be_reached(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with local_client(
        settings, anthropic=AnthropicUpstream(transport=httpx.MockTransport(down))
    ) as client:
        register_owner(client, authenticator)
        checked = client.post("/api/model/check", json={"apiKey": KEY}).json()

    assert checked == {"works": False, "message": "Couldn't reach Claude: no route"}


# --- Ollama's check ---


def test_check_ollama_lists_its_models_on_this_mac_without_cloud_ones(
    model_owner: TestClient,
) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check", json={"ollamaUrl": "http://127.0.0.1:11434"}
    )

    assert checked.status_code == 200, checked.text
    assert checked.json() == {
        "ok": True,
        "models": ["qwen3:8b", "llama3.2:latest"],
        "message": "Ollama has 2 models on this Mac: qwen3:8b, llama3.2:latest. Pick one, then "
        "check again to try it.",
    }


def test_check_ollama_tries_the_picked_model_with_a_tiny_prompt(
    model_owner: TestClient, fake_ollama: FakeOllama
) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check",
        json={"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "qwen3:8b"},
    ).json()

    assert checked["ok"] is True
    assert checked["message"] == (
        "Ollama has 2 models on this Mac: qwen3:8b, llama3.2:latest. qwen3:8b answered a tiny "
        "prompt, locally and free. It can use tools, and it reads up to 32,768 tokens at a time."
    )
    assert fake_ollama.chats[-1]["messages"] == [
        {"role": "user", "content": "Reply with the word OK."}
    ]


def test_check_ollama_says_when_the_model_cant_use_tools(model_owner: TestClient) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check",
        json={"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "llama3.2:latest"},
    ).json()

    assert checked["message"].endswith(
        "llama3.2:latest answered a tiny prompt, locally and free. It can't use tools, which "
        "qbot's Tasks need: pick a model that can."
    )


def test_check_ollama_says_when_it_lacks_the_picked_model(model_owner: TestClient) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check",
        json={"ollamaUrl": "http://127.0.0.1:11434", "ollamaModel": "mistral"},
    ).json()

    assert checked["message"].endswith(
        "It doesn't have mistral: pull it with `ollama pull mistral`, or pick another."
    )


def test_check_ollama_says_when_ollama_isnt_answering(
    settings: Settings, authenticator: SoftAuthenticator
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with local_client(settings, ollama_transport=httpx.MockTransport(down)) as client:
        register_owner(client, authenticator)
        checked = client.post(
            "/api/model/ollama-check", json={"ollamaUrl": "http://localhost:11434"}
        )

    assert checked.status_code == 502
    assert checked.json()["detail"] == (
        "Ollama isn't answering at http://localhost:11434. Start it (`ollama serve`), or check "
        "the address."
    )


def test_check_ollama_only_reaches_this_mac(model_owner: TestClient) -> None:
    checked = model_owner.post(
        "/api/model/ollama-check", json={"ollamaUrl": "http://ollama.example.com:11434"}
    )

    assert checked.status_code == 400
    assert checked.json()["detail"].startswith("Ollama's address must be on this Mac")


def test_saving_works_while_tasks_keep_writing(model_owner: TestClient) -> None:
    """Saving reads the settings, then writes them: a Task writing meanwhile can't make it fail
    with "database is locked"."""
    app: Any = model_owner.app
    database: Database = app.state.database
    stop = threading.Event()

    def busy_task() -> None:
        while not stop.is_set():
            with database.connect() as other:
                other.execute("INSERT OR REPLACE INTO secrets (name, updated_at) VALUES ('t', 'x')")

    writer = threading.Thread(target=busy_task)
    writer.start()
    try:
        statuses = [
            model_owner.put("/api/model", json={"provider": "anthropic", "taskBudgetUsd": 2})
            for _ in range(40)
        ]
    finally:
        stop.set()
        writer.join(timeout=10)

    assert {response.status_code for response in statuses} == {200}
